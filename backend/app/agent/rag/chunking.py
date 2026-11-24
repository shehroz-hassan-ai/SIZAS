import ast
import re
from dataclasses import dataclass
from pathlib import PurePosixPath

DECLARATION = re.compile(
    r"^\s*(?:(?:async\s+)?def\s+|class\s+|export\s+(?:async\s+)?function\s+|"
    r"(?:async\s+)?function\s+|export\s+class\s+|#+\s+)"
)
DECLARATION_NAME = re.compile(
    r"^\s*(?:async\s+)?(?:def|class|function)\s+([A-Za-z_$][\w$]*)"
    r"|^\s*export\s+(?:async\s+)?function\s+([A-Za-z_$][\w$]*)"
    r"|^\s*#+\s+(.+?)\s*#*\s*$"
)


@dataclass(frozen=True)
class CodeChunk:
    content: str
    line_start: int
    line_end: int
    symbol: str | None


def _python_symbols(lines: list[str], extension: str) -> dict[int, str]:
    if extension != ".py":
        return {}
    try:
        tree = ast.parse("\n".join(lines))
    except SyntaxError:
        return {}
    return {
        node.lineno: node.name
        for node in tree.body
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and isinstance(node.name, str)
    }


def _symbol_for_chunk(
    lines: list[str],
    start: int,
    end: int,
    python_symbols: dict[int, str],
) -> str | None:
    for line_number in range(start, end + 1):
        symbol = python_symbols.get(line_number)
        if symbol:
            return symbol
    for line in lines[start - 1 : end]:
        match = DECLARATION_NAME.match(line)
        if match:
            return next((value.strip() for value in match.groups() if value), None)
    return None


def chunk_source(
    path: str,
    source: str,
    *,
    maximum_chars: int,
    overlap_chars: int,
) -> list[CodeChunk]:
    if maximum_chars < 1 or overlap_chars < 0 or overlap_chars >= maximum_chars:
        raise ValueError("Chunk limits are invalid.")
    lines = source.splitlines()
    if not lines:
        return []

    pieces: list[tuple[str, int]] = []
    for line_number, line in enumerate(lines, start=1):
        if not line:
            pieces.append(("", line_number))
        else:
            pieces.extend(
                (line[offset : offset + maximum_chars], line_number)
                for offset in range(0, len(line), maximum_chars)
            )

    extension = PurePosixPath(path).suffix.lower()
    symbols = _python_symbols(lines, extension)
    chunks: list[CodeChunk] = []
    start_index = 0

    while start_index < len(pieces):
        end_index = start_index
        size = 0
        while end_index < len(pieces):
            next_size = len(pieces[end_index][0]) + (1 if end_index > start_index else 0)
            if size + next_size > maximum_chars and end_index > start_index:
                break
            size += next_size
            end_index += 1
            if size >= maximum_chars:
                break

        if end_index < len(pieces):
            minimum_boundary = start_index + max(1, (end_index - start_index) * 2 // 3)
            boundaries = [
                index
                for index in range(minimum_boundary, end_index)
                if not pieces[index][0].strip()
                or DECLARATION.match(pieces[index][0])
            ]
            if boundaries:
                end_index = boundaries[-1]
        if end_index <= start_index:
            end_index = start_index + 1

        selected = pieces[start_index:end_index]
        content = "\n".join(piece for piece, _line in selected).strip()
        if content:
            line_start = selected[0][1]
            line_end = selected[-1][1]
            chunks.append(
                CodeChunk(
                    content=content,
                    line_start=line_start,
                    line_end=line_end,
                    symbol=_symbol_for_chunk(lines, line_start, line_end, symbols),
                )
            )

        if end_index >= len(pieces):
            break
        next_start = end_index
        overlap_size = 0
        while next_start > start_index + 1:
            candidate_size = len(pieces[next_start - 1][0]) + (
                1 if overlap_size else 0
            )
            if overlap_size + candidate_size > overlap_chars:
                break
            overlap_size += candidate_size
            next_start -= 1
        start_index = max(start_index + 1, next_start)

    return chunks
