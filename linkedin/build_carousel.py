#!/usr/bin/env python3
"""Build the LinkedIn carousel directly from docs/PROJECT_OVERVIEW.md.

Run ``python3 linkedin/build_carousel.py`` from the repository. The converter
requires reportlab, markdown-it-py, beautifulsoup4, Pillow and the Lato font
family. Use --font-dir to locate Lato on a different system.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from bs4 import BeautifulSoup, NavigableString
from markdown_it import MarkdownIt
from PIL import Image
from reportlab.lib.colors import HexColor
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph


ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "docs" / "PROJECT_OVERVIEW.md"
OUTPUT = ROOT / "linkedin" / "venice-ai-tools-linkedin.pdf"
REPOSITORY = "https://github.com/muman613/venice.ai-tools"
AUTHOR = "Michael Uman"
PAGE_WIDTH, PAGE_HEIGHT = 600, 750  # Exact 4:5 portrait ratio.
MARGIN = 40
CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN
CONTENT_TOP = 676
CONTENT_BOTTOM = 52
PAPER = HexColor("#F7F8F5")
NAVY = HexColor("#14273B")
INK = HexColor("#253744")
TEAL = HexColor("#087C78")
MINT = HexColor("#7BE0CA")
MUTED = HexColor("#506471")
RULE = HexColor("#CDD9D7")
WHITE = HexColor("#FFFFFF")


def register_fonts(directory):
    """Register the four Lato text faces and the display face used in the PDF."""
    faces = {
        "Lato": "Lato-Regular.ttf",
        "Lato-Bold": "Lato-Bold.ttf",
        "Lato-Italic": "Lato-Italic.ttf",
        "Lato-BoldItalic": "Lato-BoldItalic.ttf",
        "Lato-Heavy": "Lato-Heavy.ttf",
    }
    for name, filename in faces.items():
        pdfmetrics.registerFont(TTFont(name, str(directory / filename)))
    pdfmetrics.registerFontFamily(
        "Lato", normal="Lato", bold="Lato-Bold", italic="Lato-Italic",
        boldItalic="Lato-BoldItalic",
    )


def plain(element):
    """Return a Markdown element's visible text with normalized whitespace."""
    return " ".join(element.get_text().split())


def public_url(href):
    """Resolve repository-local references to publicly accessible GitHub URLs."""
    if href.startswith(("https://", "http://")):
        return href
    relative = (SOURCE.parent / href).resolve().relative_to(ROOT)
    return f"{REPOSITORY}/blob/main/{relative.as_posix()}"


def inline_markup(element):
    """Convert inline HTML from the Markdown parser into ReportLab markup."""
    if isinstance(element, NavigableString):
        return escape(str(element).replace("\n", " "))
    content = "".join(inline_markup(child) for child in element.children)
    if element.name == "strong":
        return f"<b>{content}</b>"
    if element.name == "em":
        return f"<i>{content}</i>"
    if element.name == "a":
        return f'<link color="#087C78" href={quoteattr(public_url(element["href"]))}><u>{content}</u></link>'
    if element.name == "br":
        return "<br/>"
    return content


def load_sections():
    """Read and group the Markdown's heading, paragraphs, lists and images."""
    html = MarkdownIt("commonmark").enable("table").render(SOURCE.read_text(encoding="utf-8"))
    elements = BeautifulSoup(html, "html.parser").find_all(recursive=False)
    title = plain(elements[0])
    sections = {}
    for element in elements[1:]:
        if element.name == "h2":
            heading = plain(element)
            sections[heading] = []
        else:
            sections[heading].append(element)
    return title, sections


class Carousel:
    """Lay out source blocks on measured portrait slides with overflow checks."""

    def __init__(self, output, title):
        """Set up the PDF canvas, document metadata, and type hierarchy."""
        self.title = title
        self.pdf = canvas.Canvas(str(output), pagesize=(PAGE_WIDTH, PAGE_HEIGHT), pageCompression=1)
        self.pdf.setTitle(f"{title} — From creative idea to finished media")
        self.pdf.setAuthor(AUTHOR)
        self.pdf.setSubject("Multimedia production workflows using Venice AI and Suno")
        self.page = 0
        self.y = CONTENT_TOP
        self.styles = {
            "title": ParagraphStyle("title", fontName="Lato-Heavy", fontSize=34, leading=38, textColor=NAVY),
            "body": ParagraphStyle("body", fontName="Lato", fontSize=21, leading=26, textColor=INK),
            "feature": ParagraphStyle("feature", fontName="Lato", fontSize=24, leading=31, textColor=INK),
            "list": ParagraphStyle("list", fontName="Lato", fontSize=21, leading=26, textColor=INK),
            "caption": ParagraphStyle("caption", fontName="Lato", fontSize=18, leading=23, textColor=MUTED),
            "label": ParagraphStyle("label", fontName="Lato-Bold", fontSize=14, leading=18, textColor=TEAL),
            "row_title": ParagraphStyle("row_title", fontName="Lato-Bold", fontSize=22, leading=25, textColor=TEAL),
            "row_body": ParagraphStyle("row_body", fontName="Lato", fontSize=21, leading=25, textColor=INK),
            "link": ParagraphStyle("link", fontName="Lato", fontSize=21, leading=26, textColor=TEAL),
        }

    def _line(self, x1, y1, x2, y2, color=RULE):
        self.pdf.setStrokeColor(color)
        self.pdf.setLineWidth(1)
        self.pdf.line(x1, y1, x2, y2)

    def _label(self, text, x, y, color=MUTED, align="left", size=12):
        self.pdf.setFillColor(color)
        self.pdf.setFont("Lato-Bold", size)
        if align == "right":
            self.pdf.drawRightString(x, y, text)
        else:
            self.pdf.drawString(x, y, text)

    def _reserve(self, height):
        if self.y - height < CONTENT_BOTTOM:
            raise RuntimeError(f"Page {self.page} overflows by {CONTENT_BOTTOM - self.y + height:.1f} pt")

    def _paragraph(self, markup, style, *, x=MARGIN, width=CONTENT_WIDTH, gap=16):
        paragraph = Paragraph(markup, self.styles[style])
        _, height = paragraph.wrap(width, PAGE_HEIGHT)
        self._reserve(height)
        paragraph.drawOn(self.pdf, x, self.y - height)
        self.y -= height + gap

    def begin_page(self, heading, *, section=None):
        """Start a content slide with the shared page furniture and heading."""
        if self.page:
            self.pdf.showPage()
        self.page += 1
        self.pdf.setFillColor(PAPER)
        self.pdf.rect(0, 0, PAGE_WIDTH, PAGE_HEIGHT, stroke=0, fill=1)
        self.pdf.setFillColor(TEAL)
        self.pdf.rect(MARGIN, PAGE_HEIGHT - 52, 6, 19, stroke=0, fill=1)
        self._label(self.title, MARGIN + 15, PAGE_HEIGHT - 49, NAVY, size=14)
        self._label(AUTHOR, PAGE_WIDTH - MARGIN, PAGE_HEIGHT - 49, align="right", size=13)
        self._line(MARGIN, PAGE_HEIGHT - 61, PAGE_WIDTH - MARGIN, PAGE_HEIGHT - 61)
        self._line(MARGIN, 43, PAGE_WIDTH - MARGIN, 43)
        self._label(f"{self.page:02d}", PAGE_WIDTH - MARGIN, 24, TEAL, align="right", size=13)
        self._label("github.com/muman613/venice.ai-tools", MARGIN, 24, size=12)
        self.pdf.linkURL(REPOSITORY, (MARGIN, 20, 330, 38), relative=0, thickness=0)
        self.y = CONTENT_TOP
        if section:
            self._paragraph(escape(section), "label", gap=8)
        self._paragraph(escape(heading), "title", gap=20)

    def cover(self, subtitle, tagline):
        """Draw the dedicated editorial-style cover, including the author credit."""
        self.page = 1
        pdf = self.pdf
        pdf.setFillColor(NAVY)
        pdf.rect(0, 0, PAGE_WIDTH, PAGE_HEIGHT, stroke=0, fill=1)

        # A restrained media-timeline motif frames the typography.
        pdf.setFillColor(MINT)
        pdf.rect(MARGIN, 674, 80, 9, stroke=0, fill=1)
        pdf.setStrokeColor(HexColor("#365367"))
        pdf.setLineWidth(1.5)
        for offset in (0, 16, 32):
            pdf.roundRect(388 + offset, 639 + offset, 140, 58, 10, stroke=1, fill=0)
        pdf.setFillColor(MINT)
        pdf.roundRect(441, 655, 73, 13, 6, stroke=0, fill=1)

        title_style = ParagraphStyle("cover_title", fontName="Lato-Heavy", fontSize=71, leading=73, textColor=WHITE)
        title = Paragraph(escape(self.title).replace(" ", "<br/>", 1), title_style)
        _, title_height = title.wrap(CONTENT_WIDTH, PAGE_HEIGHT)
        title.drawOn(pdf, MARGIN, 595 - title_height)

        subtitle_style = ParagraphStyle("cover_subtitle", fontName="Lato-Bold", fontSize=37, leading=43, textColor=MINT)
        paragraph = Paragraph(escape(subtitle), subtitle_style)
        _, height = paragraph.wrap(CONTENT_WIDTH, PAGE_HEIGHT)
        paragraph.drawOn(pdf, MARGIN, 397 - height)

        tagline_style = ParagraphStyle("cover_tagline", fontName="Lato", fontSize=23, leading=31, textColor=WHITE)
        paragraph = Paragraph(escape(tagline), tagline_style)
        _, height = paragraph.wrap(CONTENT_WIDTH, PAGE_HEIGHT)
        paragraph.drawOn(pdf, MARGIN, 276 - height)

        self._line(MARGIN, 119, PAGE_WIDTH - MARGIN, 119, HexColor("#4D6877"))
        self._label(AUTHOR, MARGIN, 82, WHITE, size=23)
        self._label("01", PAGE_WIDTH - MARGIN, 24, MINT, align="right", size=13)

    def paragraph(self, element, *, style="body", gap=13):
        """Draw a source paragraph, preserving inline emphasis and links."""
        self._paragraph(inline_markup(element), style, gap=gap)

    def steps(self, items, start=1):
        """Draw a series of numbered workflow items without splitting steps."""
        for number, item in enumerate(items, start=start):
            self._label(f"{number:02d}", MARGIN, self.y - 22, TEAL, size=20)
            self._paragraph(inline_markup(item), "list", x=MARGIN + 43, width=CONTENT_WIDTH - 43, gap=19)

    def benefits(self, items):
        """Draw a group of benefit bullets with a consistent accent marker."""
        for item in items:
            self.pdf.setFillColor(TEAL)
            self.pdf.roundRect(MARGIN, self.y - 18, 6, 15, 3, stroke=0, fill=1)
            self._paragraph(inline_markup(item), "list", x=MARGIN + 20, width=CONTENT_WIDTH - 20, gap=19)

    def image(self, element, caption, *, width=CONTENT_WIDTH):
        """Embed the complete source screenshot with its original caption."""
        path = (SOURCE.parent / element.img["src"]).resolve()
        with Image.open(path) as image:
            height = width * image.height / image.width
        self._reserve(height + 12)
        x = (PAGE_WIDTH - width) / 2
        self.pdf.setFillColor(WHITE)
        self.pdf.setStrokeColor(RULE)
        self.pdf.roundRect(x - 5, self.y - height - 5, width + 10, height + 10, 6, stroke=1, fill=1)
        self.pdf.drawImage(ImageReader(str(path)), x, self.y - height, width=width, height=height, mask="auto")
        self.y -= height + 17
        self.paragraph(caption, style="caption", gap=0)

    def use_cases(self, table):
        """Present the source table as stacked label-and-description rows."""
        headers = table.thead.find_all("th")
        self._paragraph(" &nbsp; / &nbsp; ".join(escape(plain(header)) for header in headers), "label", gap=17)
        for index, row in enumerate(table.tbody.find_all("tr")):
            title, description = row.find_all("td")
            if index:
                self._line(MARGIN, self.y + 5, PAGE_WIDTH - MARGIN, self.y + 5)
                self.y -= 8
            self._paragraph(inline_markup(title), "row_title", gap=4)
            self._paragraph(inline_markup(description), "row_body", gap=13)

    def links(self, primary, references):
        """Show the source links in a compact, clickable reference area."""
        self._paragraph(inline_markup(primary), "link", gap=5)
        visible_url = REPOSITORY.removeprefix("https://")
        self._paragraph(f'<link href={quoteattr(REPOSITORY)} color="#087C78">{escape(visible_url)}</link>', "caption", gap=15)
        for anchor in references.find_all("a"):
            self._paragraph(inline_markup(anchor), "link", gap=5)

    def save(self):
        """Close the final slide and write the PDF file."""
        self.pdf.save()


def build(output, font_dir):
    """Compose each slide from the corresponding original Markdown blocks."""
    register_fonts(font_dir)
    title, sections = load_sections()
    headings = list(sections)
    intro, song, video, toolkit, iteration, use_cases, start = headings
    doc = Carousel(output, title)

    tagline, *introduction = sections[intro]
    doc.cover(intro, plain(tagline))
    doc.begin_page(intro)
    for paragraph in introduction:
        doc.paragraph(paragraph)

    overview, workflow, suno_image, suno_caption = sections[song]
    steps = workflow.find_all("li", recursive=False)
    doc.begin_page(song)
    doc.paragraph(overview)
    doc.steps(steps[:2])
    doc.begin_page(song)
    doc.steps(steps[2:], start=3)
    doc.begin_page("Suno Music Project", section=song)
    doc.image(suno_image, suno_caption)

    cinematic, *video_content = sections[video]
    cinematic_paragraphs = video_content[:3]
    slideshow, *slideshow_paragraphs = video_content[3:]
    for heading, paragraphs in ((cinematic, cinematic_paragraphs), (slideshow, slideshow_paragraphs)):
        doc.begin_page(plain(heading), section=video)
        for paragraph in paragraphs:
            doc.paragraph(paragraph)

    (story, story_one, story_two, visual, generator, editor, edit_image, edit_caption,
     motion, motion_one, motion_two, voice, voice_one, voice_two) = sections[toolkit]
    doc.begin_page(plain(story), section=toolkit)
    doc.paragraph(story_one, style="feature", gap=22)
    doc.paragraph(story_two, style="feature")
    doc.begin_page(plain(visual), section=toolkit)
    doc.paragraph(generator)
    doc.paragraph(editor, gap=15)
    doc.begin_page("Image Editor", section=plain(visual))
    doc.image(edit_image, edit_caption)
    doc.begin_page(plain(motion), section=toolkit)
    doc.paragraph(motion_one, style="feature", gap=22)
    doc.paragraph(motion_two, style="feature")
    doc.begin_page(plain(voice), section=toolkit)
    doc.paragraph(voice_one, style="feature", gap=22)
    doc.paragraph(voice_two, style="feature")

    explanation, bullets = sections[iteration]
    benefits = bullets.find_all("li", recursive=False)
    doc.begin_page(iteration)
    doc.paragraph(explanation)
    doc.benefits(benefits[:2])
    doc.begin_page(iteration)
    doc.benefits(benefits[2:4])
    doc.begin_page(iteration)
    doc.benefits(benefits[4:])

    doc.begin_page(use_cases)
    doc.use_cases(sections[use_cases][0])

    setup, invitation, primary, references = sections[start]
    doc.begin_page(start)
    doc.paragraph(setup)
    doc.paragraph(invitation)
    doc.links(primary, references)
    doc.save()
    print(f"Created {output} ({doc.page} pages)")


def main():
    """Accept optional output and font locations, then generate the carousel."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--font-dir", type=Path, default=Path("/usr/share/fonts/truetype/lato"))
    args = parser.parse_args()
    build(args.output, args.font_dir)


if __name__ == "__main__":
    main()
