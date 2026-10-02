import asyncio
import re
from pydantic import BaseModel, Field
from youtube_transcript_api import YouTubeTranscriptApi

from blockhost_cli.context.text import truncate_text
from blockhost_cli.tools_manager.base import Tool, Tool_kind, ToolInvocation, ToolResult


# ── Schema ─────────────────────────────────────────────────────

class YouTubeTranscriptParams(BaseModel):
    url: str | None = Field(default=None, description="YouTube video URL or video ID")
    link: str | None = Field(default=None, description="YouTube video URL or video ID")
    video_id: str | None = Field(default=None, description="YouTube video ID or URL")
    input: str | None = Field(default=None, description="YouTube video URL or video ID")


# ── Helpers ────────────────────────────────────────────────────

def _extract_video_id(url_or_id: str | None) -> str | None:
    if not url_or_id:
        return None
    url_or_id = str(url_or_id).strip()
    match = re.search(
        r"(?:v=|\/embed\/|\/v\/|youtu\.be\/|\/shorts\/|^)([0-9A-Za-z_-]{11})(?:[&?#]|$)",
        url_or_id,
    )
    if match:
        return match.group(1)
    cleaned = url_or_id.split("?")[0].split("&")[0].split("/")[-1]
    return cleaned if cleaned else None


def _fetch_transcript_text(video_id: str) -> tuple[str, str, int]:
    """
    Fetch transcript for video_id.
    Prefers English transcripts directly; if in another language, uses YouTube's
    built-in translation to avoid rate-limiting external translation services.
    Returns: (transcript_text, language_code, total_length)
    """
    ytt = YouTubeTranscriptApi()
    transcript_list = ytt.list(video_id)

    # 1. Look for English transcripts (manual or auto-generated)
    try:
        t = transcript_list.find_transcript(["en", "en-US", "en-GB", "en-CA", "en-IN"])
        snippets = t.fetch()
        full_text = " ".join(s.text for s in snippets)
        return full_text, t.language_code, len(full_text)
    except Exception:
        pass

    # 2. Look for any available transcript
    try:
        t = next(iter(transcript_list))
    except Exception as exc:
        raise RuntimeError(f"No transcripts found for video {video_id}: {exc}")

    if t.language_code.startswith("en"):
        snippets = t.fetch()
        full_text = " ".join(s.text for s in snippets)
        return full_text, t.language_code, len(full_text)

    # 3. Use official YouTube translation if available (single request, zero rate limits)
    if t.is_translatable:
        try:
            translated_t = t.translate("en")
            snippets = translated_t.fetch()
            full_text = " ".join(s.text for s in snippets)
            return full_text, f"{t.language_code}->en(youtube)", len(full_text)
        except Exception:
            pass

    # 4. Fallback to original transcript text, attempting limited translation if needed
    snippets = t.fetch()
    full_text = " ".join(s.text for s in snippets)
    try:
        from deep_translator import GoogleTranslator

        translator = GoogleTranslator(source="auto", target="en")
        # Translate at most first 4000 chars to avoid HTTP 429
        sample = full_text[:4000]
        translated = translator.translate(sample)
        return translated, f"{t.language_code}->en(google)", len(full_text)
    except Exception:
        return full_text, t.language_code, len(full_text)


# ── Tool ───────────────────────────────────────────────────────

class YouTubeTranscriptTool(Tool):
    name = "youtube_transcript"
    description = "Fetch YouTube video transcript for summarization or analysis."
    tool_kind = Tool_kind.NETWORK
    schema = YouTubeTranscriptParams

    async def execute(self, invocation: ToolInvocation) -> ToolResult:
        try:
            raw_target = None
            for key in ("url", "link", "video_id", "input", "query", "target"):
                val = invocation.params.get(key)
                if isinstance(val, str) and val.strip():
                    raw_target = val.strip()
                    break

            if not raw_target:
                for val in invocation.params.values():
                    if isinstance(val, str) and val.strip():
                        raw_target = val.strip()
                        break

            if not raw_target:
                return ToolResult.error_result("Missing YouTube video URL or ID in parameters.")

            video_id = _extract_video_id(raw_target)
            if not video_id:
                return ToolResult.error_result(f"Could not extract a valid YouTube video ID from: {raw_target}")

            text, lang, original_len = await asyncio.to_thread(_fetch_transcript_text, video_id)
            if not text:
                return ToolResult.error_result(f"Empty transcript for video {video_id}.")

            # Cap transcript to a safe token budget (~24k chars / ~5k tokens) to prevent context overflow
            MAX_CHARS = 24_000
            if len(text) > MAX_CHARS:
                cutoff = text.rfind(". ", 0, MAX_CHARS)
                if cutoff <= 0:
                    cutoff = MAX_CHARS
                excerpt = text[:cutoff].strip()
                output = (
                    f"[YouTube Transcript Excerpt: Showing {len(excerpt):,} of {original_len:,} characters "
                    f"({original_len // 5:,} words). Language: {lang}]\n\n"
                    f"{excerpt}\n\n"
                    f"[... remaining {original_len - len(excerpt):,} characters omitted for token budget]"
                )
            else:
                output = text

            display_output = truncate_text(
                output,
                model="gpt-4o-mini",
                max_tokens=240,
                suffix="\n...[truncated for display]",
            )
            is_truncated = display_output != output

            return ToolResult.success_result(
                output=output,
                display_output=display_output if is_truncated else None,
                truncated=is_truncated,
                metadata={
                    "video_id": video_id,
                    "language": lang,
                    "length": original_len,
                },
            )
        except Exception as e:
            return ToolResult.error_result(f"Transcript error: {e}")