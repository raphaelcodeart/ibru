"""Excel (.xlsx) exports with IBRU styling: bold red header, euro format,
filters, frozen header row, sensible column widths."""

import io
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from fastapi.responses import Response
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.web import TZ, sheet_text

EURO = '#,##0.00 "€";[Red]-#,##0.00 "€"'
UNIT = '#,##0.0000 "€"'
PCT = '0.00"%"'


@dataclass
class Col:
    title: str
    kind: str = "text"   # text | int | euro (cents) | unit (euro, Decimal) | pct | date | datetime
    width: int = 0


def _value(v, kind):
    if v is None or v == "":
        return None
    if kind == "euro":
        return int(v) / 100
    if kind in ("unit", "pct"):
        return float(v)
    if kind == "datetime" and isinstance(v, datetime):
        return v.astimezone(TZ).replace(tzinfo=None)
    if isinstance(v, Decimal):
        return float(v)
    return sheet_text(v)


def workbook(sheets: list[tuple[str, list[Col], list[list]]], info: list[tuple[str, object]] | None = None) -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    head_font = Font(bold=True, color="FFFFFF")
    head_fill = PatternFill("solid", fgColor="0B0D12")
    accent = PatternFill("solid", fgColor="E4002B")
    for title, cols, rows in sheets:
        ws = wb.create_sheet(title[:31])
        start = 1
        if info:
            for k, v in info:
                ws.cell(row=start, column=1, value=k).font = Font(bold=True)
                ws.cell(row=start, column=2, value=_value(v, "text") if not isinstance(v, tuple) else _value(*v))
                if isinstance(v, tuple):
                    ws.cell(row=start, column=2).number_format = {"euro": EURO, "unit": UNIT, "pct": PCT}.get(v[1], "General")
                start += 1
            start += 1
        for j, c in enumerate(cols, 1):
            cell = ws.cell(row=start, column=j, value=c.title)
            cell.font, cell.fill = head_font, (accent if j == 1 else head_fill)
            cell.alignment = Alignment(vertical="center")
        for i, row in enumerate(rows, start + 1):
            for j, (c, v) in enumerate(zip(cols, row), 1):
                cell = ws.cell(row=i, column=j, value=_value(v, c.kind))
                if c.kind == "euro":
                    cell.number_format = EURO
                elif c.kind == "unit":
                    cell.number_format = UNIT
                elif c.kind == "pct":
                    cell.number_format = PCT
                elif c.kind == "date":
                    cell.number_format = "DD/MM/YYYY"
                elif c.kind == "datetime":
                    cell.number_format = "DD/MM/YYYY HH:MM"
        for j, c in enumerate(cols, 1):
            longest = max([len(str(c.title))] + [len(str(r[j - 1])) for r in rows[:500] if j - 1 < len(r) and r[j - 1] is not None])
            ws.column_dimensions[get_column_letter(j)].width = c.width or min(48, max(10, longest + 3))
        ws.freeze_panes = ws.cell(row=start + 1, column=1)
        if rows:
            ws.auto_filter.ref = f"A{start}:{get_column_letter(len(cols))}{start + len(rows)}"
        ws.sheet_view.showGridLines = False
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def response(filename: str, sheets, info=None) -> Response:
    return Response(workbook(sheets, info),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


def today_tag() -> str:
    return date.today().strftime("%Y%m%d")
