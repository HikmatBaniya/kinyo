"""Site editor page documents.

A page is an ordered list of sections. Each section has an id, a type, a hidden switch and settings.
Every setting is optional: an empty setting means "use the store's theme", so a page built from the
defaults looks exactly like the store did before the editor existed, and later Brand and theme
changes still reach it. Section types are a closed list; the storefront skips any type it doesn't know.
"""
import json
import re
from typing import Annotated, Literal, Union

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

DOC_VERSION = 1
MAX_SECTIONS = 40
MAX_DOC_BYTES = 256 * 1024
SectionId = Annotated[str, Field(pattern=r"^[a-z0-9_-]{1,24}$")]
Hex = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]


def _link(v: str | None) -> str | None:
    """Buttons may point inside the store (/products/...), to https sites, email or phone. Nothing else:
    no javascript:, data: or protocol-relative //evil links."""
    if v in (None, ""):
        return None
    v = v.strip()
    if re.fullmatch(r"/(?!/)[\w\-./?=&%#~+]*", v) or re.fullmatch(r"https://[^\s<>\"']+", v) \
            or re.fullmatch(r"mailto:[^\s<>\"']+", v) or re.fullmatch(r"tel:\+?[0-9 ()-]{3,20}", v):
        return v
    raise ValueError("Links can go to a page in your store (starting with /), an https:// address, mailto: or tel:")


Link = Annotated[str | None, Field(None, max_length=500), AfterValidator(_link)]
VIDEO = re.compile(r"https://(?:www\.|m\.)?(?:youtube\.com/(?:watch\?v=|shorts/|embed/)|youtu\.be/)([\w-]{11})(?:[?&#].*)?"
                   r"|https://(?:www\.)?vimeo\.com/(\d{6,12})(?:[?#].*)?")


def _video(v: str | None) -> str | None:
    if v in (None, ""):
        return None
    if not VIDEO.fullmatch(v.strip()):
        raise ValueError("Paste a YouTube or Vimeo link")
    return v.strip()


VideoUrl = Annotated[str | None, Field(None, max_length=300), AfterValidator(_video)]
Text = lambda n: Annotated[str | None, Field(None, max_length=n)]  # noqa: E731
Image = Annotated[str | None, Field(None, max_length=600)]


class _Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------- layout sections: around every storefront page ----------
class AnnouncementSettings(_Settings):
    text: str | None = Field(None, max_length=160)  # None = the store's tagline
    tone: Literal["brand", "dark"] | None = None


class HeaderSettings(_Settings):
    style: Literal["classic", "centered", "bar", "minimal"] | None = None
    show: Literal["both", "logo", "name"] | None = None


class MainSettings(_Settings):
    pass


class FooterSettings(_Settings):
    style: Literal["simple", "brand"] | None = None


# ---------- home sections ----------
class BannerSettings(_Settings):
    image_url: str | None = Field(None, max_length=600)
    title: str | None = Field(None, max_length=80)
    subtitle: str | None = Field(None, max_length=160)
    cta: str | None = Field(None, max_length=30)
    layout: Literal["card", "full", "split", "below"] | None = None
    height: Literal["short", "medium", "tall"] | None = None
    align: Literal["left", "center"] | None = None
    shade: Literal["dark", "light", "none"] | None = None


class ProductsSettings(_Settings):
    intro: Literal["title", "featured", "block", "statement"] | None = None
    card: Literal["standard", "editorial", "bold", "framed", "overlay"] | None = None
    grid: Literal["comfortable", "airy", "dense", "large"] | None = None


# ---------- content sections (home page, M3) ----------
Align = Literal["left", "center"]
Width = Literal["narrow", "wide"]
Tone = Literal["plain", "soft", "brand"]  # background: page, a light tint, or the brand colour


class RichTextSettings(_Settings):
    heading: Text(120) = None
    body: Text(3000) = None
    button: Text(30) = None
    link: Link = None
    align: Align | None = None
    mobile_align: Align | None = None
    tone: Tone | None = None


class ImageTextSettings(_Settings):
    image_url: Image = None
    heading: Text(120) = None
    body: Text(2000) = None
    button: Text(30) = None
    link: Link = None
    image_side: Literal["left", "right"] | None = None
    tone: Tone | None = None


class GallerySettings(_Settings):
    heading: Text(120) = None
    columns: Literal["2", "3", "4"] | None = None
    mobile_columns: Literal["1", "2"] | None = None
    shape: Literal["square", "portrait", "landscape"] | None = None


class TestimonialsSettings(_Settings):
    heading: Text(120) = None
    tone: Tone | None = None


class FaqSettings(_Settings):
    heading: Text(120) = None
    tone: Tone | None = None


class VideoSettings(_Settings):
    heading: Text(120) = None
    url: VideoUrl = None
    caption: Text(300) = None


class ContactSettings(_Settings):
    heading: Text(120) = None
    body: Text(600) = None
    phone: Annotated[str | None, Field(None, max_length=20, pattern=r"^\+?[0-9 ()-]{6,20}$")] = None
    whatsapp: Annotated[str | None, Field(None, max_length=20, pattern=r"^\+?[0-9 ()-]{6,20}$")] = None
    email: Annotated[str | None, Field(None, max_length=120, pattern=r"^[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+$")] = None
    address: Text(300) = None
    hours: Text(200) = None
    tone: Tone | None = None


class _Block(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: SectionId


class ImageBlockSettings(_Settings):
    image_url: Image = None
    caption: Text(120) = None
    link: Link = None


class QuoteBlockSettings(_Settings):
    quote: Text(600) = None
    name: Text(80) = None
    detail: Text(80) = None  # e.g. "Kathmandu" or "Bought a pashmina"


class QuestionBlockSettings(_Settings):
    question: Text(200) = None
    answer: Text(1500) = None


class LinkBlockSettings(_Settings):
    label: Text(40) = None
    link: Link = None


class LinkBlock(_Block):
    """A menu link in the header or footer."""
    type: Literal["link"]
    settings: LinkBlockSettings = LinkBlockSettings()


class ImageBlock(_Block):
    type: Literal["image"]
    settings: ImageBlockSettings = ImageBlockSettings()


class QuoteBlock(_Block):
    type: Literal["quote"]
    settings: QuoteBlockSettings = QuoteBlockSettings()


class QuestionBlock(_Block):
    type: Literal["question"]
    settings: QuestionBlockSettings = QuestionBlockSettings()


Device = Literal["desktop", "mobile"]


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: SectionId
    hidden: bool = False
    show_on: Device | None = None  # None: every screen; "desktop": computers and tablets only; "mobile": phones only


class AnnouncementSection(_Section):
    type: Literal["announcement"]
    settings: AnnouncementSettings = AnnouncementSettings()


class HeaderSection(_Section):
    type: Literal["header"]
    settings: HeaderSettings = HeaderSettings()
    blocks: list[LinkBlock] = Field(default_factory=list, max_length=8)  # menu under the header


class MainSection(_Section):
    """Where the page's own content goes inside the layout. Exactly one, never hidden."""
    type: Literal["main"]
    settings: MainSettings = MainSettings()


class FooterSection(_Section):
    type: Literal["footer"]
    settings: FooterSettings = FooterSettings()
    blocks: list[LinkBlock] = Field(default_factory=list, max_length=12)  # footer links


class BannerSection(_Section):
    type: Literal["banner"]
    settings: BannerSettings = BannerSettings()


class ProductsSection(_Section):
    """The product list with its heading, filters and grid. Exactly one on the home page."""
    type: Literal["products"]
    settings: ProductsSettings = ProductsSettings()


class ProductMainSettings(_Settings):
    image_side: Literal["left", "right"] | None = None
    back_link: Literal["show", "hide"] | None = None
    description: Literal["below", "beside"] | None = None  # under the photos, or in the column with the price


class ProductMainSection(_Section):
    """The product itself: photos, title, price, options and add to cart. Exactly one on the product page."""
    type: Literal["product_main"]
    settings: ProductMainSettings = ProductMainSettings()


class RelatedSettings(_Settings):
    heading: Text(120) = None
    count: Literal["4", "8"] | None = None


class RelatedSection(_Section):
    """More products from the same category, or the newest ones."""
    type: Literal["related"]
    settings: RelatedSettings = RelatedSettings()


class CollectionHeaderSettings(_Settings):
    align: Align | None = None
    tone: Tone | None = None
    text: Text(600) = None  # shown under the category name on every category page


class CollectionHeaderSection(_Section):
    """The category name at the top of a category page."""
    type: Literal["collection_header"]
    settings: CollectionHeaderSettings = CollectionHeaderSettings()


class RichTextSection(_Section):
    type: Literal["rich_text"]
    settings: RichTextSettings = RichTextSettings()


class ImageTextSection(_Section):
    type: Literal["image_text"]
    settings: ImageTextSettings = ImageTextSettings()


class GallerySection(_Section):
    type: Literal["gallery"]
    settings: GallerySettings = GallerySettings()
    blocks: list[ImageBlock] = Field(default_factory=list, max_length=12)


class TestimonialsSection(_Section):
    type: Literal["testimonials"]
    settings: TestimonialsSettings = TestimonialsSettings()
    blocks: list[QuoteBlock] = Field(default_factory=list, max_length=12)


class FaqSection(_Section):
    type: Literal["faq"]
    settings: FaqSettings = FaqSettings()
    blocks: list[QuestionBlock] = Field(default_factory=list, max_length=20)


class VideoSection(_Section):
    type: Literal["video"]
    settings: VideoSettings = VideoSettings()


class ContactSection(_Section):
    type: Literal["contact"]
    settings: ContactSettings = ContactSettings()


CONTENT_TYPES = {"rich_text", "image_text", "gallery", "testimonials", "faq", "video", "contact"}

Section = Annotated[
    Union[AnnouncementSection, HeaderSection, MainSection, FooterSection, BannerSection, ProductsSection,
          RichTextSection, ImageTextSection, GallerySection, TestimonialsSection, FaqSection, VideoSection, ContactSection,
          ProductMainSection, RelatedSection, CollectionHeaderSection],
    Field(discriminator="type"),
]

# Which section types each page kind accepts, and which must appear exactly once.
KINDS: dict[str, dict] = {
    "layout": {"allowed": {"announcement", "header", "main", "footer"}, "once": {"main", "header", "footer"}, "required": {"main"}},
    "home": {"allowed": {"banner", "products"} | CONTENT_TYPES, "once": {"products"}, "required": {"products"}},
    # every product page; the product's own details sit in product_main
    "product": {"allowed": {"product_main", "related"} | CONTENT_TYPES, "once": {"product_main", "related"}, "required": {"product_main"}},
    # every category page (/collections/<name>)
    "collection": {"allowed": {"collection_header", "products", "banner"} | CONTENT_TYPES, "once": {"collection_header", "products"}, "required": {"products"}},
    # pages the seller adds (About, Contact...), stored as kind "p:<name>"
    "page": {"allowed": {"banner"} | CONTENT_TYPES, "once": set(), "required": set()},
}
FIXED_KINDS = ("layout", "home", "product", "collection")
CUSTOM_KIND = re.compile(r"^p:[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?$")
KIND_PATTERN = r"^(layout|home|product|collection|p:[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?)$"
MAX_CUSTOM_PAGES = 20
# sections that are the page itself: never hidden, on every screen
FIXED_SECTIONS = {"main", "products", "product_main"}


def rules_for(kind: str) -> dict:
    return KINDS["page" if CUSTOM_KIND.match(kind) else kind]
PageKind = Annotated[str, Field(pattern=KIND_PATTERN)]


Font = Literal["display", "sans", "serif", "elegant", "classic", "grotesk", "rounded", "condensed", "mono"]


class StyleTokens(BaseModel):
    """Site-wide look set in the site editor. Empty values follow Brand and theme (same names as DesignTokens)."""
    model_config = ConfigDict(extra="forbid")
    headingFont: Font | None = None
    bodyFont: Font | None = None
    scheme: Literal["light", "dark"] | None = None
    page: Hex | None = None
    accent: Hex | None = None
    radius: int | None = Field(None, ge=0, le=32)
    frame: Literal["soft", "sharp", "outlined"] | None = None
    controls: Literal["pill", "boxed"] | None = None
    announce: Literal["brand", "dark"] | None = None
    image: Literal["portrait", "tall", "square", "landscape"] | None = None
    button: Literal["rounded", "pill", "square"] | None = None


class PageStyles(BaseModel):
    model_config = ConfigDict(extra="forbid")
    primary: Hex | None = None  # brand colour
    tokens: StyleTokens = StyleTokens()

    def is_empty(self) -> bool:
        return self.primary is None and not self.tokens.model_dump(exclude_none=True)


class PageDoc(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = DOC_VERSION
    sections: list[Section] = Field(default_factory=list, max_length=MAX_SECTIONS)
    styles: PageStyles | None = None  # layout page only: the whole site's look
    title: Text(80) = None  # added pages only: the page's name, in the browser tab and as its heading

    def check_for(self, kind: str) -> "PageDoc":
        """Rules that depend on the page kind. Raises ValueError with a message for the seller."""
        rules = rules_for(kind)
        if self.styles is not None and kind != "layout":
            raise ValueError("Site styles belong to the layout page")
        custom = bool(CUSTOM_KIND.match(kind))
        if custom and not (self.title or "").strip():
            raise ValueError("Give the page a title")
        if not custom and self.title is not None:
            raise ValueError("Only added pages have a title")
        ids = [s.id for s in self.sections]
        if len(ids) != len(set(ids)):
            raise ValueError("Two sections have the same id")
        for s in self.sections:
            bids = [b.id for b in getattr(s, "blocks", [])]
            if len(bids) != len(set(bids)):
                raise ValueError("Two items in a section have the same id")
        for s in self.sections:
            if s.type not in rules["allowed"]:
                raise ValueError(f"A {s.type} section can't go on this page")
        for t in rules["once"]:
            if sum(s.type == t for s in self.sections) > 1:
                raise ValueError(f"This page can have only one {t} section")
        for t in rules["required"]:
            if not any(s.type == t for s in self.sections):
                raise ValueError(f"This page needs a {t} section")
        if any(s.type in FIXED_SECTIONS and s.hidden for s in self.sections):
            raise ValueError("The page content can't be hidden")
        if any(s.type in FIXED_SECTIONS and s.show_on for s in self.sections):
            raise ValueError("The page content and products show on every screen")
        if len(json.dumps(self.model_dump(mode="json"))) > MAX_DOC_BYTES:
            raise ValueError("This page is too large. Remove some sections.")
        return self


class PageOut(BaseModel):
    kind: PageKind
    draft: PageDoc
    published: PageDoc
    version: int  # 0 = never saved
    published_at: str | None
    customized: bool  # a published copy exists (customers see the page document, not the defaults)
    can_edit: bool  # the plan includes the site editor and the user may change the design


class PageSaveIn(BaseModel):
    doc: PageDoc
    base_version: int = Field(ge=0)


class PagePublishIn(BaseModel):
    base_version: int = Field(ge=1)


# ---------- saved sections (the seller's library) and page import / export ----------
MAX_SAVED_SECTIONS = 50
# Sections that make sense on their own on another page. The page itself (products, product details, page
# content) and the header and footer are part of the page's structure, so they stay out of the library.
SAVEABLE_TYPES = CONTENT_TYPES | {"banner", "announcement", "related", "collection_header"}
Name = Annotated[str, Field(min_length=1, max_length=80)]


class SavedSectionIn(BaseModel):
    name: Name
    section: Section


class SavedSectionRename(BaseModel):
    name: Name


class SavedSectionOut(BaseModel):
    id: str
    name: str
    type: str
    section: Section
    created_at: str


EXPORT_FORMAT = "kinyo-pages"


class PagesBundle(BaseModel):
    """What the Export button writes and the Import button reads: drafts of the chosen pages, and the library."""
    model_config = ConfigDict(extra="ignore")
    format: str
    version: int = 1
    pages: dict[str, dict] = Field(default_factory=dict, max_length=MAX_CUSTOM_PAGES + len(FIXED_KINDS))
    saved_sections: list[dict] = Field(default_factory=list, max_length=MAX_SAVED_SECTIONS)


class PagesImportIn(BaseModel):
    bundle: PagesBundle
    kinds: list[str] | None = None  # None: every page in the file
    dry_run: bool = False  # check and report only, change nothing
