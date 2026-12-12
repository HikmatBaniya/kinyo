"""Site editor page documents.

A page is an ordered list of sections. Each section has an id, a type, a hidden switch and settings.
Every setting is optional: an empty setting means "use the store's theme", so a page built from the
defaults looks exactly like the store did before the editor existed, and later Brand and theme
changes still reach it. Section types are a closed list; the storefront skips any type it doesn't know.
"""
import json
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field

DOC_VERSION = 1
MAX_SECTIONS = 40
MAX_DOC_BYTES = 256 * 1024
SectionId = Annotated[str, Field(pattern=r"^[a-z0-9_-]{1,24}$")]
Hex = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]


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


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: SectionId
    hidden: bool = False


class AnnouncementSection(_Section):
    type: Literal["announcement"]
    settings: AnnouncementSettings = AnnouncementSettings()


class HeaderSection(_Section):
    type: Literal["header"]
    settings: HeaderSettings = HeaderSettings()


class MainSection(_Section):
    """Where the page's own content goes inside the layout. Exactly one, never hidden."""
    type: Literal["main"]
    settings: MainSettings = MainSettings()


class FooterSection(_Section):
    type: Literal["footer"]
    settings: FooterSettings = FooterSettings()


class BannerSection(_Section):
    type: Literal["banner"]
    settings: BannerSettings = BannerSettings()


class ProductsSection(_Section):
    """The product list with its heading, filters and grid. Exactly one on the home page."""
    type: Literal["products"]
    settings: ProductsSettings = ProductsSettings()


Section = Annotated[
    Union[AnnouncementSection, HeaderSection, MainSection, FooterSection, BannerSection, ProductsSection],
    Field(discriminator="type"),
]

# Which section types each page kind accepts, and which must appear exactly once.
KINDS: dict[str, dict] = {
    "layout": {"allowed": {"announcement", "header", "main", "footer"}, "once": {"main", "header", "footer"}, "required": {"main"}},
    "home": {"allowed": {"banner", "products"}, "once": {"products"}, "required": {"products"}},
}
PageKind = Literal["layout", "home"]


class PageDoc(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = DOC_VERSION
    sections: list[Section] = Field(default_factory=list, max_length=MAX_SECTIONS)

    def check_for(self, kind: str) -> "PageDoc":
        """Rules that depend on the page kind. Raises ValueError with a message for the seller."""
        rules = KINDS[kind]
        ids = [s.id for s in self.sections]
        if len(ids) != len(set(ids)):
            raise ValueError("Two sections have the same id")
        for s in self.sections:
            if s.type not in rules["allowed"]:
                raise ValueError(f"A {s.type} section can't go on this page")
        for t in rules["once"]:
            if sum(s.type == t for s in self.sections) > 1:
                raise ValueError(f"This page can have only one {t} section")
        for t in rules["required"]:
            if not any(s.type == t for s in self.sections):
                raise ValueError(f"This page needs a {t} section")
        if any(s.type == "main" and s.hidden for s in self.sections):
            raise ValueError("The page content can't be hidden")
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
