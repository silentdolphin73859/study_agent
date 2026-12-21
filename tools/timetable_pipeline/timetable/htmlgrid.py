"""基于标准库 HTMLParser 的表格解析（用于正方旧版 / 强智等 HTML 课表）。

输出结构::

    tables = [  # 表
        [  # 行
            [  # 单元格
                "第一行\\n第二行",  # <br> 被转换为换行
                ...
            ],
            ...
        ],
        ...
    ]
"""
from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import List, Optional


def _clean_cell(parts: List[str]) -> str:
    text = "".join(parts)
    text = text.replace("\xa0", " ")
    lines = []
    for line in text.split("\n"):
        line = re.sub(r"[ \t\u3000]+", " ", line).strip()
        if line:
            lines.append(line)
    return "\n".join(lines)


class _TableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: List[List[List[str]]] = []
        self._depth = 0
        self._table: Optional[List[List[str]]] = None
        self._row: Optional[List[str]] = None
        self._cell: Optional[List[str]] = None

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag == "table":
            self._depth += 1
            if self._depth == 1:
                self._table = []
                self._row = None
                self._cell = None
            return
        if self._depth != 1:
            return
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th"):
            self._cell = []
        elif tag == "br" and self._cell is not None:
            self._cell.append("\n")

    def handle_startendtag(self, tag, attrs):
        if tag.lower() == "br" and self._cell is not None:
            self._cell.append("\n")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "table":
            if self._depth == 1 and self._table is not None:
                self.tables.append(self._table)
                self._table = None
            self._depth = max(0, self._depth - 1)
            return
        if self._depth != 1:
            return
        if tag in ("td", "th"):
            if self._row is not None and self._cell is not None:
                self._row.append(_clean_cell(self._cell))
            self._cell = None
        elif tag == "tr":
            if self._table is not None and self._row is not None:
                self._table.append(self._row)
            self._row = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)


def parse_tables(html: str) -> List[List[List[str]]]:
    parser = _TableParser()
    parser.feed(html or "")
    parser.close()
    return parser.tables


def find_table(html: str, needles: List[str]) -> Optional[List[List[str]]]:
    """返回第一个「所有 needles 都出现在某行」的表格。"""
    for table in parse_tables(html):
        for row in table:
            joined = " ".join(row)
            if all(n in joined for n in needles):
                return table
    return None


def table_rows_with(table: List[List[str]], needle: str) -> List[List[str]]:
    return [row for row in table if any(needle in cell for cell in row)]
