"""Turn docs/test-checklist.md into a fillable PDF: a checkbox per test, notes per section.

    pip install reportlab
    python3 tools/checklist_pdf.py docs/test-checklist.md safety-helper-test-checklist.pdf

The meeting ID and passcode are blank fields on the PDF, so it can be shared
without them and filled in on the day.
"""
from __future__ import annotations

import re
import sys

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import letter
from reportlab.lib.utils import simpleSplit
from reportlab.pdfgen import canvas

W, H = letter
M = 54                     # margin
TEXT = HexColor("#1d1d1b")
MUTED = HexColor("#555049")
RULE = HexColor("#cfcac0")


def parse(md: str):
    title, intro, sections = "", [], []
    for block in re.split(r"\n\s*\n", md.strip()):
        block = block.strip()
        if block.startswith("# "):
            title = block[2:].strip()
        elif block.startswith("## "):
            sections.append({"name": block[3:].strip(), "items": []})
        elif re.match(r"^\d+\. ", block):
            lines = block.split("\n")
            num, action = lines[0].split(". ", 1)
            expect = " ".join(l.strip() for l in lines[1:])
            sections[-1]["items"].append((num, action.strip(), expect.removeprefix("Expect:").strip()))
        elif not sections:
            intro.append(block.replace("\n", " "))
    return title, intro, sections


class Doc:
    def __init__(self, path: str, title: str):
        self.c = canvas.Canvas(path, pagesize=letter)
        self.c.setTitle(title)
        self.c.setAuthor("Safety Helper project")
        self.y = H - M
        self.page = 1
        self.fields = 0

    def need(self, h: float):
        if self.y - h < M + 20:
            self.footer()
            self.c.showPage()
            self.page += 1
            self.y = H - M

    def footer(self):
        self.c.setFont("Helvetica", 9)
        self.c.setFillColor(MUTED)
        self.c.drawRightString(W - M, M - 18, f"Page {self.page}")

    def para(self, text: str, font="Helvetica", size=11, color=TEXT, indent=0.0, gap=4.0):
        lines = simpleSplit(text, font, size, W - 2 * M - indent)
        lead = size * 1.35
        self.need(lead * len(lines) + gap)
        self.c.setFont(font, size)
        self.c.setFillColor(color)
        for line in lines:
            self.c.drawString(M + indent, self.y - size, line)
            self.y -= lead
        self.y -= gap

    def field(self, label: str, width: float, x: float):
        self.c.setFont("Helvetica-Bold", 10)
        self.c.setFillColor(TEXT)
        self.c.drawString(x, self.y - 10, label)
        lw = self.c.stringWidth(label, "Helvetica-Bold", 10) + 6
        self.fields += 1
        self.c.acroForm.textfield(name=f"f{self.fields}", tooltip=label, x=x + lw, y=self.y - 15, width=width - lw,
                                  height=18, borderWidth=0.5, borderColor=RULE, fillColor=None, textColor=TEXT,
                                  fontSize=10, forceBorder=True)

    def notes(self, label: str, height: float = 54):
        self.need(height + 22)
        self.c.setFont("Helvetica-Bold", 10)
        self.c.setFillColor(TEXT)
        self.c.drawString(M, self.y - 10, label)
        self.y -= 14
        self.fields += 1
        self.c.acroForm.textfield(name=f"f{self.fields}", tooltip=label, x=M, y=self.y - height, width=W - 2 * M,
                                  height=height, borderWidth=0.5, borderColor=RULE, fillColor=None, textColor=TEXT,
                                  fontSize=10, fieldFlags="multiline", forceBorder=True)
        self.y -= height + 14

    def item(self, num: str, action: str, expect: str):
        indent = 44
        a = simpleSplit(action, "Helvetica-Bold", 11, W - 2 * M - indent)
        e = simpleSplit("Expect: " + expect, "Helvetica", 10.5, W - 2 * M - indent)
        h = len(a) * 15 + len(e) * 14 + 12
        self.need(h)
        top = self.y
        self.fields += 1
        self.c.acroForm.checkbox(name=f"c{num}", tooltip=f"Test {num} done", x=M, y=top - 15, size=14,
                                 buttonStyle="check", borderColor=MUTED, fillColor=None, forceBorder=True)
        self.c.setFont("Helvetica-Bold", 11)
        self.c.setFillColor(TEXT)
        self.c.drawRightString(M + indent - 6, top - 12, f"{num}.")
        y = top
        for line in a:
            self.c.drawString(M + indent, y - 12, line)
            y -= 15
        self.c.setFont("Helvetica", 10.5)
        self.c.setFillColor(MUTED)
        for line in e:
            self.c.drawString(M + indent, y - 11, line)
            y -= 14
        self.y = y - 10

    def heading(self, text: str):
        self.need(60)
        self.y -= 6
        self.c.setStrokeColor(RULE)
        self.c.line(M, self.y, W - M, self.y)
        self.y -= 8
        self.para(text, "Helvetica-Bold", 14, gap=6)

    def save(self):
        self.footer()
        self.c.save()


def main(src: str, out: str):
    title, intro, sections = parse(open(src, encoding="utf-8").read())
    d = Doc(out, title)
    d.para(title, "Helvetica-Bold", 20, gap=8)
    for p in intro:
        d.para(p, gap=6)
    d.need(60)
    third = (W - 2 * M - 20) / 2
    d.field("Meeting ID:", third, M)
    d.field("Passcode:", third, M + third + 20)
    d.y -= 26
    d.field("Date:", third, M)
    d.field("Tester(s):", third, M + third + 20)
    d.y -= 30
    for s in sections:
        d.heading(s["name"])
        for num, action, expect in s["items"]:
            d.item(num, action, expect)
        d.notes(f"Notes: {s['name']}")
    d.save()
    print(f"Wrote {out}: {sum(len(s['items']) for s in sections)} tests in {len(sections)} sections, {d.page} pages.")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Usage: python3 tools/checklist_pdf.py docs/test-checklist.md OUTPUT.pdf")
    main(sys.argv[1], sys.argv[2])
