"""Serialize bounded report aggregates only. No raw ledger or profile data."""
import csv
from decimal import Decimal
from io import BytesIO, StringIO
from unicodedata import category
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import Response


def rows(report):
    yield "FinOps", report["timezone"], str(report["start"] or "Всё время"), str(report["end"] or "")
    if report.get("filtered"):
        yield "Отчёт с фильтрами", "Выборка операций", "", ""
    yield "Валюта", "Показатель", "Детали", "Значение"
    for item in report["totals"]:
        code = item["currency"] or "Без валюты"
        for key, title in (("count","Операции"), ("income","Доходы"), ("expense","Расходы"),
                           ("net","Чистый поток"), ("daily","Средний расход в день"),
                           ("monthly","Средний расход за календарный месяц"), ("largest","Крупнейшая операция"),
                           ("largest_expense","Крупнейший расход"), ("forecast","Прогноз расходов")):
            if item[key] is not None:
                yield code, title, "", Decimal(item[key])
        prev = item["previous"]
        if prev:
            dates = f'{prev["start"]} — {prev["end"]}'
            yield code, "Предыдущие расходы", dates, Decimal(prev["expense"])
            yield code, "Изменение расходов", dates, Decimal(prev["change"])
        for kind, title in (("income","Доходы"), ("expense","Расходы")):
            for group in item["groups"]:
                if group["type"] == kind:
                    yield code, title+" · топ-5", group["name"], Decimal(group["amount"])
            for p in item["points"]:
                length = {"day":10, "month":7, "year":4}[item["step"]]
                yield code, title+" · до 36 активных интервалов", str(p["date"])[:length], Decimal(p[kind])


    for series in report.get("balances", []):
        code = series["currency"]
        yield code, "Активные счета", "До периода", Decimal(series["opening"])
        for point in series["points"]:
            length = {"day":10, "month":7, "year":4}[series["step"]]
            yield code, "Остаток с переводами", str(point["date"])[:length], Decimal(point["value"])
        yield code, "Активные счета", "На конец периода", Decimal(series["closing"])


def clean(value):
    return "".join(ch if not category(ch).startswith("C") else " " for ch in str(value))


def csv_cell(value):
    if isinstance(value, Decimal):
        return format(value, "f").replace(".", ",")
    text = clean(value)
    return "'" + text if text.lstrip().startswith(tuple("=+-@＝＋－＠")) else text


def spreadsheet(data):
    ns = "http://schemas.openxmlformats.org/"
    rel = ns+"officeDocument/2006/relationships"
    sheet = ns+"spreadsheetml/2006/main"
    mime = "application/vnd.openxmlformats-officedocument.spreadsheetml"

    def link(kind, target):
        return (f'<Relationships xmlns="{ns}package/2006/relationships">'
                f'<Relationship Id="rId1" Type="{rel}/{kind}" Target="{target}"/></Relationships>')

    def cell(value):
        if isinstance(value, Decimal) and len(value.as_tuple().digits) <= 15:
            return f'<c t="n"><v>{value:f}</v></c>'
        return '<c t="inlineStr"><is><t xml:space="preserve">'+escape(clean(value))+'</t></is></c>'

    out = BytesIO()
    with ZipFile(out, "w", compression=ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",
            f'<Types xmlns="{ns}package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            f'<Override PartName="/xl/workbook.xml" ContentType="{mime}.sheet.main+xml"/>'
            f'<Override PartName="/xl/worksheets/sheet1.xml" ContentType="{mime}.worksheet+xml"/></Types>')
        z.writestr("_rels/.rels", link("officeDocument","xl/workbook.xml"))
        z.writestr("xl/_rels/workbook.xml.rels", link("worksheet","worksheets/sheet1.xml"))
        z.writestr("xl/workbook.xml", f'<workbook xmlns="{sheet}" xmlns:r="{rel}">'
                   '<sheets><sheet name="FinOps" sheetId="1" r:id="rId1"/></sheets></workbook>')
        body = "".join("<row>"+"".join(map(cell,row))+"</row>" for row in data)
        z.writestr("xl/worksheets/sheet1.xml", f'<worksheet xmlns="{sheet}"><cols>'
                   '<col min="1" max="1" width="17" customWidth="1"/>'
                   '<col min="2" max="3" width="42" customWidth="1"/>'
                   '<col min="4" max="4" width="25" customWidth="1"/>'
                   f'</cols><sheetData>{body}</sheetData></worksheet>')
    return out.getvalue()


def download(report, fmt):
    if fmt == "csv":
        out = StringIO(newline="")
        writer = csv.writer(out, delimiter=";", quoting=csv.QUOTE_ALL)
        writer.writerows(map(csv_cell, row) for row in rows(report))
        content = out.getvalue().encode("utf-8-sig")
        media = "text/csv"
    else:
        content = spreadsheet(rows(report))
        media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(content, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="finops-report.{fmt}"',
        "Cache-Control":"private, no-store", "X-Content-Type-Options":"nosniff"})
