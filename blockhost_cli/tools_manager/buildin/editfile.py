from pathlib import Path

from pydantic import BaseModel, Field

from blockhost_cli.tools_manager.base import FileDiff, Tool, Tool_kind, ToolConfirmation, ToolInvocation, ToolResult
from blockhost_cli.utils.path import ensure_parent_directory, resolve_path


class EditParams(BaseModel):
    path: str = Field(
        ...,
        description="Path to the file to edit (relative to working directory or absolute path)",
    )
    old_string: str = Field(
        "",
        description="The exact text to find and replace. Must match exactly including all whitespace and indentation. For new files, leave this empty.",
    )
    new_string: str = Field(
        ...,
        description="The text to replace old_string with. Can be empty to delete text",
    )
    replace_all: bool = Field(
        False, description="Replace all occurrences of old_string (default: false)"
    )

class EditFileTool(Tool):
    name = "edit"
    description = (
        "Edit a file by replacing text. The old_string must match exactly "
        "(including whitespace and indentation) and must be unique in the file "
        "unless replace_all is true. Use this for precise, surgical edits. "
        "For creating new files or complete rewrites, use write_file instead."
    )
    tool_kind = Tool_kind.WRITE
    schema = EditParams


    async def get_confirmation(self, invocation:ToolInvocation)->ToolConfirmation|None:
        params = EditParams(**invocation.params)
        path = resolve_path(invocation.cwd,params.path)

        is_new_file = not path.exists()
        action = "created" if is_new_file else "updated"

        is_outside = not path.resolve().is_relative_to(invocation.cwd.resolve())
        if is_new_file:
            diff = FileDiff(path,old_content="",new_content=params.new_string,is_new_file=True)
            return ToolConfirmation(
                tool_name=self.name,
                params=invocation.params,
                description=f"Create new file path{path}",
                diff=diff,
                affected_paths=[path],
                is_dangerous=is_outside,
            )
        old_content = path.read_text(encoding="utf-8")

        if params.replace_all:
            new_content = old_content.replace(params.old_string,params.new_string)
        else:
            new_content = old_content.replace(params.old_string,params.new_string,1)

        diff = FileDiff(
            path=path,
            old_content=old_content,
            new_content=new_content
        )

        return ToolConfirmation(
            tool_name=self.name,
            params=invocation.params,
            description=f"action Edit File path{path}",
            diff=diff,
            affected_paths=[path],
            is_dangerous=is_outside,
        )

    
    async def execute(self, invocation:ToolInvocation)->ToolResult:
        params = EditParams(**invocation.params)

        path = resolve_path(invocation.cwd,params.path)

        if not path.exists():

            if params.old_string:
                return ToolResult.error_result(f"file does not exists: {path} create a new file if file does not exists")
            
            try:
                ensure_parent_directory(path)
                path.write_text(params.new_string, encoding="utf-8")
            except OSError as e:
                return ToolResult.error_result(f"failed to write file: {e}")
            line_count = len(params.new_string.splitlines())

            return ToolResult.success_result(
                f"created path: {path} {line_count} no of lines",
                diff = FileDiff(path,old_content="",new_content=params.new_string,is_new_file=True),
                metadata={
                    'path':str(path),
                    "is_new_file":True,
                    "lines":line_count
                }

            )
        old_content = path.read_text(encoding="utf-8")

        if not params.old_string:
            return ToolResult.error_result(f"old_string is empty but file exists: {path} . provide old_string to edit or use write_file to override")
        occurence_count = old_content.count(params.old_string)
        if occurence_count == 0 :
            return self._no_match_error(params.old_string,old_content,path)
        
        if occurence_count >1 and params.replace_all == False:
            return ToolResult(
                success=False,
                output="",
                error=(
                    f"old_string found {occurence_count} times in {path}. "
                    "Either: \n"
                    "1. Provide more context to make the match unique or\n"
                    "2. Set replace_all=true to replace all occurrences"
                ),
                metadata={
                    "occurence_count": occurence_count,
                },
            )
        if params.replace_all == True:
            new_content = old_content.replace(params.old_string,params.new_string)
            replace_count = occurence_count
        else:
            new_content = old_content.replace(params.old_string,params.new_string,1)
            replace_count = 1
        if new_content == old_content:
            return ToolResult.error_result(
                "No change made - old_string equals new_string"
            )
        try:
            path.write_text(new_content,encoding="utf-8")
        except IOError as e :
            return ToolResult.error_result(f"failed to write file: {e}")
        old_lines = len(old_content.splitlines())
        new_lines = len(new_content.splitlines())
        line_diff = new_lines-old_lines
        diff_msg = " "
        if line_diff > 0:
            diff_msg = f" (+{line_diff} lines)"
        elif line_diff < 0:
            diff_msg = f" ({line_diff} lines)"

        return ToolResult.success_result(
            f"Edited {path} replaced {replace_count} occurence(s) and{diff_msg} ",
            diff = FileDiff(
                path=path,
                old_content=old_content,
                new_content=new_content,
            ),
            metadata={
                "path":str(path),
                "replace_count":replace_count,
                "line_diff" :line_diff,
            }
        )
        
    def _no_match_error(self, old_string: str, content: str, path: Path) -> ToolResult:
        lines = content.splitlines()

        partial_matches = []
        search_terms = old_string.split()[:5]

        if search_terms:
            first_term = search_terms[0]
            for i, line in enumerate(lines, 1):
                if first_term in line:
                    partial_matches.append((i, line.strip()[:80]))
                    if len(partial_matches) >= 3:
                        break

        error_msg = f"old_string not found in {path}."

        if partial_matches:
            error_msg += "\n\nPossible similar lines:"
            for line_num, line_preview in partial_matches:
                error_msg += f"\n  Line {line_num}: {line_preview}"
            error_msg += "\n\nMake sure old_string matches exactly (including whitespace and indentation)."
        else:
            error_msg += (
                " Make sure the text matches exactly, including:\n"
                "- All whitespace and indentation\n"
                "- Line breaks\n"
                "- Any invisible characters\n"
                "Try re-reading the file using read_file tool and then editing."
            )

        return ToolResult.error_result(error_msg)
    
    
        
