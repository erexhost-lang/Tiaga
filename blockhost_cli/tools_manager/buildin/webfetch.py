
from urllib.parse import urlparse
import asyncio
import ipaddress
import socket
import httpx
from ddgs import DDGS

from pydantic import BaseModel
from pydantic import Field


from blockhost_cli.context.text import truncate_text
from blockhost_cli.tools_manager.base import Tool, Tool_kind, ToolInvocation, ToolResult



class WebFetchParams(BaseModel):
    url: str = Field(..., description="URL to fetch (must be http:// or https://)")
    timeout: int = Field(
        30,
        ge=5,
        le=120,
        description="Request timeout in seconds (default: 120)",
    )


def _is_blocked_address(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True for addresses the tool must never touch: loopback, RFC1918,
    link-local (incl. cloud metadata 169.254.169.254), reserved, multicast,
    and unspecified."""
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


async def _assert_public_host(url: str) -> None:
    """Resolve the URL's host and refuse private/reserved targets (SSRF guard)."""
    parsed = urlparse(url)
    host = parsed.hostname
    if not host:
        raise ValueError("URL has no host")
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, None)
    except socket.gaierror as e:
        raise ValueError(f"Could not resolve host {host!r}: {e}")
    for info in infos:
        addr = info[4][0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            continue
        if _is_blocked_address(ip):
            raise ValueError(
                f"Blocked: {host} resolves to a private/reserved address ({addr})"
            )


class WebFetchTool(Tool):
    name = "web_fetch"
    description = "Fetch content from a URL. Returns the response body as text"
    tool_kind = Tool_kind.NETWORK
    schema = WebFetchParams

    async def execute(self, invocation: ToolInvocation):
        params = WebFetchParams(**invocation.params)
        parsed = urlparse(params.url)

        if not parsed.scheme or parsed.scheme not in ("http", "https"):
            return ToolResult.error_result(f"Url must be http:// or https://")

        # Follow redirects manually so every hop gets the same SSRF check —
        # a pre-flight check alone is bypassed by a redirect to a metadata IP.
        url = params.url
        response = None
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(params.timeout),
                follow_redirects=False,
            ) as client:
                for _hop in range(6):
                    await _assert_public_host(url)
                    response = await client.get(url)
                    if response.is_redirect and response.next_request is not None:
                        url = str(response.next_request.url)
                        continue
                    break
                if response is None:
                    return ToolResult.error_result("Request failed: no response")
                response.raise_for_status()
                text = response.text
        except ValueError as e:
            return ToolResult.error_result(str(e))
        except httpx.HTTPStatusError as e:
            return ToolResult.error_result(
                f"HTTP {e.response.status_code}: {e.response.reason_phrase}",
            )
        except Exception as e:
            return ToolResult.error_result(f"Request failed: {e}")

        if len(text) > 100 * 1024:
            text = text[: 100 * 1024] + "\n... [content truncated]"

        return ToolResult.success_result(
            text,
            metadata={
                "status_code": response.status_code,
                "content_length": len(response.content),
            },
        )
