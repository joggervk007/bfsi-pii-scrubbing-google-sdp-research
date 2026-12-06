"""Update batch results in XLSX without rendering or diagnostic sidecars.

Only the three result worksheets and the extra-detection table are rewritten.
All other ZIP members (including styles and shared strings) are copied intact.
"""
from __future__ import annotations

from pathlib import Path
import posixpath
import re
import xml.etree.ElementTree as ET
from zipfile import ZipFile

S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
ET.register_namespace("x", S)
ET.register_namespace("r", R)


def tag(name):
    return f"{{{S}}}{name}"


def column(number):
    result = ""
    while number:
        number, digit = divmod(number - 1, 26)
        result = chr(65 + digit) + result
    return result


def column_number(address):
    result = 0
    for char in re.sub(r"\d", "", address):
        result = result * 26 + ord(char) - 64
    return result


def target_path(source, target):
    return target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join(posixpath.dirname(source), target))


def update_workbook(source: Path, data: dict, destination: Path):
    """Apply one document's comparison, validating its scope and metric counts."""
    if source.resolve() == destination.resolve():
        raise ValueError("Use a separate output path so the input stays recoverable")
    with ZipFile(source) as archive:
        strings = []
        if "xl/sharedStrings.xml" in archive.namelist():
            strings = ["".join(node.itertext()) for node in ET.fromstring(archive.read("xl/sharedStrings.xml"))]

        def value(cell):
            if cell is None:
                return None
            if cell.get("t") == "inlineStr":
                return "".join(cell.find(tag("is")).itertext())
            text = cell.findtext(tag("v"))
            return strings[int(text)] if cell.get("t") == "s" and text is not None else text

        def cells(row):
            return {re.sub(r"\d", "", node.get("r")): node for node in row.findall(tag("c"))}

        def write(row, col, content, template=None, formula=None):
            address = f"{col}{row.get('r')}"
            cell = next((node for node in row if node.get("r") == address), None)
            if cell is None:
                cell = ET.Element(tag("c"), {"r": address})
                if template is not None and template.get("s") is not None:
                    cell.set("s", template.get("s"))
                row.append(cell)
            for child in list(cell):
                cell.remove(child)
            cell.attrib.pop("t", None)
            if formula is not None:
                ET.SubElement(cell, tag("f")).text = formula
            if isinstance(content, (int, float, bool)):
                ET.SubElement(cell, tag("v")).text = str(int(content)) if isinstance(content, bool) else str(content)
            elif content is not None:
                cell.set("t", "inlineStr")
                text = ET.SubElement(ET.SubElement(cell, tag("is")), tag("t"))
                text.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
                text.text = str(content)
            row[:] = sorted(row, key=lambda node: column_number(node.get("r")))

        book = ET.fromstring(archive.read("xl/workbook.xml"))
        rels = {node.get("Id"): node.get("Target") for node in ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))}
        paths = {node.get("name"): target_path("xl/workbook.xml", rels[node.get(f"{{{R}}}id")]) for node in book.find(tag("sheets"))}
        roots = {name: ET.fromstring(archive.read(paths[name])) for name in ("PII Annotations", "Extra Detections", "Run Summary")}
        rows = {name: {int(row.get("r")): row for row in root.find(tag("sheetData"))} for name, root in roots.items()}
        annotations = rows["PII Annotations"]
        if [value(cells(annotations[1]).get(column(c))) for c in range(17, 27)] != data["result_headers"]:
            raise ValueError("Result schema changed")
        filename = data["document_filename"]
        expected_rows = {number for number, row in annotations.items() if value(cells(row).get("B")) == filename}
        updates = data["updates"]
        if len(updates) != len(expected_rows) or {item["row_number"] for item in updates} != expected_rows:
            raise ValueError("Updates must cover exactly this document's annotations")
        if any(len(item["values"]) != 10 for item in updates):
            raise ValueError("Invalid result row width")
        totals = [len(updates), sum(item["values"][1] == 1 for item in updates), sum(item["values"][1] == 0 for item in updates), sum(item["values"][6] == "Partial only" for item in updates), sum(item["values"][8] == 1 for item in updates)]
        if totals != [data[key] for key in ("annotation_count", "found_count", "not_found_count", "partial_only_count", "annotation_originals_remaining")]:
            raise ValueError("Comparison metrics disagree with result rows")
        if any(value(cells(annotations[number]).get("R")) is not None for number in expected_rows):
            raise ValueError("Document already has results")
        for item in updates:
            row = annotations[item["row_number"]]
            for c, content in enumerate(item["values"], 17):
                write(row, column(c), content)

        extra_rows = rows["Extra Detections"]
        if any(value(cells(row).get("A")) == filename for number, row in extra_rows.items() if number > 1):
            raise ValueError("Document already has extra detections")
        extra_root = roots["Extra Detections"]
        previous = extra_rows[max(extra_rows)]
        for contents in data["extra_detections"]:
            if len(contents) != 10 or contents[0] != filename:
                raise ValueError("Invalid extra detection")
            number = max(extra_rows) + 1
            row = ET.SubElement(extra_root.find(tag("sheetData")), tag("row"), {"r": str(number), "ht": "42", "customHeight": "1"})
            templates = cells(previous)
            for c, content in enumerate(contents, 1):
                template = templates.get(column(c))
                if previous.get("r") == "1":
                    # A new dataset has headers but no existing body row to copy.
                    style = data.get("extra_detection_styles", {}).get(column(c))
                    template = ET.Element(tag("c"), {"s": str(style)}) if style is not None else None
                write(row, column(c), content, template)
            extra_rows[number] = row

        summary_rows = rows["Run Summary"]
        if any(value(cell) == filename for cell in summary_rows[2]):
            raise ValueError("Summary already includes document")
        last = max(column_number(cell.get("r")) for cell in summary_rows[1])
        col = column(last + 1)
        count = max(annotations)
        values = [filename, filename, data["pages_processed"], data["min_likelihood"], data["raw_google_findings"], data["google_findings_after_filtering"], data["local_exact_matches"], data["applied_replacements"], data["unmatched_findings"], totals[0], totals[1], totals[2], totals[3], totals[1] / totals[0] if totals[0] else 0, totals[4], len(data["extra_detections"])]
        formulas = {14: f'IFERROR({col}11/{col}10,0)'}
        for number, tail in ((10, ""), (11, f",'PII Annotations'!$R$2:$R${count},1"), (12, f",'PII Annotations'!$R$2:$R${count},0"), (13, f",'PII Annotations'!$W$2:$W${count},\"Partial only\""), (15, f",'PII Annotations'!$Y$2:$Y${count},1")):
            formulas[number] = f"COUNTIFS('PII Annotations'!$B$2:$B${count},{col}$2{tail})"
        for number, content in enumerate(values, 1):
            row = summary_rows[number]
            write(row, col, content, cells(row).get(column(last)), formulas.get(number))
        ET.SubElement(roots["Run Summary"].find(tag("cols")), tag("col"), {"min": str(last + 1), "max": str(last + 1), "width": "38", "customWidth": "1"})
        replacements = {}
        if data["extra_detections"]:
            sheet_path = paths["Extra Detections"]
            rel_path = posixpath.join(posixpath.dirname(sheet_path), "_rels", posixpath.basename(sheet_path) + ".rels")
            for relationship in ET.fromstring(archive.read(rel_path)):
                if relationship.get("Type", "").endswith("/table"):
                    path = target_path(sheet_path, relationship.get("Target"))
                    table = ET.fromstring(archive.read(path))
                    table.set("ref", f"A1:J{max(extra_rows)}")
                    auto_filter = table.find(tag("autoFilter"))
                    if auto_filter is not None:
                        auto_filter.set("ref", table.get("ref"))
                    replacements[path] = ET.tostring(table, encoding="utf-8", xml_declaration=True)
        for name, root in roots.items():
            dimension = root.find(tag("dimension"))
            if dimension is not None:
                dimension.set("ref", f"A1:{'Z' if name == 'PII Annotations' else 'J' if name == 'Extra Detections' else col}{max(rows[name])}")
            replacements[paths[name]] = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        with ZipFile(destination, "w") as output:
            for member in archive.infolist():
                output.writestr(member, replacements.get(member.filename, archive.read(member.filename)))
