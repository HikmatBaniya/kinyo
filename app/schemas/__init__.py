import re
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_serializer, field_validator

from app.models import OrderStatus, PaymentStatus, ProductStatus, Role, StoreStatus


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# auth
class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=1, max_length=120)


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class UserOut(ORM):
    id: UUID
    email: EmailStr
    full_name: str
    is_platform_admin: bool
    avatar_url: str | None = None
    has_password: bool = True  # False for accounts made with Google that never set one
    google_linked: bool = False
    password_changed_at: datetime | None = None
    created_at: datetime | None = None

    @classmethod
    def of(cls, u) -> "UserOut":
        return cls(id=u.id, email=u.email, full_name=u.full_name, is_platform_admin=u.is_platform_admin, avatar_url=u.avatar_url,
                   has_password=u.password_hash is not None, google_linked=u.google_sub is not None,
                   password_changed_at=u.password_changed_at, created_at=u.created_at)


class ProfileIn(BaseModel):
    full_name: str = Field(min_length=1, max_length=120)


class PasswordChangeIn(BaseModel):
    current_password: str | None = Field(None, max_length=128)  # not needed when setting a first password
    new_password: str = Field(min_length=8, max_length=128)


class ForgotPasswordIn(BaseModel):
    email: EmailStr


class ResetPasswordIn(BaseModel):
    token: str = Field(max_length=2000)
    new_password: str = Field(min_length=8, max_length=128)


class ResetCheckOut(BaseModel):
    email: str  # partly hidden, e.g. ni***@gmail.com


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


# stores
class StoreCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    slug: str


# Keep in step with kinyo-frontend/src/lib/design.ts TEMPLATES.
TEMPLATES = (
    "market", "boutique", "bazaar", "atelier", "thread", "bloom", "harvest", "spice",
    "himal", "kiln", "circuit", "grid", "glow", "pure", "mono", "pop",
)


class StoreOut(ORM):
    id: UUID
    name: str
    slug: str
    status: StoreStatus
    currency: str
    theme: dict
    logo_url: str | None = None
    shipping_fee: Decimal = Decimal("0")
    free_shipping_over: Decimal | None = None
    payment_mode: Literal["cod", "khalti", "both"] = "cod"
    khalti_enabled: bool = False


class MyStoreOut(StoreOut):
    role: Role


class FilterSettings(BaseModel):
    """Which shopping filters the storefront shows. Off unless the owner turns them on."""
    enabled: bool = False
    category: bool = True
    price: bool = True
    stock: bool = True
    sale: bool = True
    sort: bool = True


# Storefront design system. Keep in step with kinyo-frontend/src/lib/design.ts.
Font = Literal["display", "sans", "serif", "elegant", "classic", "grotesk", "rounded", "condensed", "mono"]
Hex = Field(None, pattern=r"^#[0-9a-fA-F]{6}$")


class DesignTokens(BaseModel):
    headingFont: Font | None = None
    bodyFont: Font | None = None
    scheme: Literal["light", "dark"] | None = None
    page: str | None = Hex
    accent: str | None = Hex
    radius: int | None = Field(None, ge=0, le=32)
    frame: Literal["soft", "sharp", "outlined"] | None = None
    controls: Literal["pill", "boxed"] | None = None
    announce: Literal["brand", "dark"] | None = None
    image: Literal["portrait", "tall", "square", "landscape"] | None = None
    button: Literal["rounded", "pill", "square"] | None = None


class DesignSections(BaseModel):
    header: Literal["classic", "centered", "bar", "minimal"] | None = None
    intro: Literal["title", "featured", "block", "statement"] | None = None
    card: Literal["standard", "editorial", "bold", "framed", "overlay"] | None = None
    grid: Literal["comfortable", "airy", "dense", "large"] | None = None
    footer: Literal["simple", "brand"] | None = None


class DesignOverrides(BaseModel):
    """Owner's changes on top of their template. Only values they changed are kept."""
    tokens: DesignTokens = DesignTokens()
    sections: DesignSections = DesignSections()


class Theme(BaseModel):
    template: str = "market"
    design: DesignOverrides = DesignOverrides()
    primary: str = Field("#14183a", pattern=r"^#[0-9a-fA-F]{6}$")
    tagline: str = Field("", max_length=120)
    header: Literal["both", "logo", "name"] = "both"  # what the store header shows
    # Optional homepage banner
    banner_url: str | None = Field(None, max_length=600)
    banner_title: str = Field("", max_length=80)
    banner_subtitle: str = Field("", max_length=160)
    banner_cta: str = Field("", max_length=30)
    # How the banner sits on the page: a rounded card, edge to edge, image beside text, or text under the image
    banner_layout: Literal["card", "full", "split", "below"] = "card"
    banner_height: Literal["short", "medium", "tall"] = "medium"
    banner_align: Literal["left", "center"] = "left"
    banner_shade: Literal["dark", "light", "none"] = "dark"  # tint over the photo so text stays readable
    filters: FilterSettings = FilterSettings()

    @field_validator("template")
    @classmethod
    def _t(cls, v):
        if v not in TEMPLATES:
            raise ValueError("Unknown template")
        return v

    @field_serializer("design")
    def _design(self, d: DesignOverrides):
        # Store only what the owner changed, so template updates reach everything else.
        return {k: v for k, v in d.model_dump(exclude_none=True).items() if v}


class StoreSettings(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=120)
    logo_url: str | None = None
    shipping_fee: Decimal | None = Field(None, ge=0, max_digits=12, decimal_places=2)
    free_shipping_over: Decimal | None = Field(None, ge=0, max_digits=12, decimal_places=2)
    theme: Theme | None = None
    payment_mode: Literal["cod", "khalti", "both"] | None = None
    khalti_enabled: bool | None = None
    khalti_public_key: str | None = Field(None, max_length=300)
    khalti_secret_key: str | None = Field(None, max_length=300)


class PaymentSettingsOut(BaseModel):
    khalti_enabled: bool
    payment_mode: Literal["cod", "khalti", "both"] = "cod"
    khalti_public_key: str | None = None
    has_khalti_secret: bool = False


class DiscordChannelsOut(BaseModel):
    channels: dict[str, bool]
    daily_reports: bool = True
    weekly_reports: bool = False


DiscordChannel = Literal["basic", "orders", "payments", "system_alerts", "reports"]


class DiscordWebhookIn(BaseModel):
    webhook_url: Any = Field(json_schema_extra={"type": "string", "writeOnly": True})
    daily_reports: bool = True
    weekly_reports: bool = False


class DiscordReportScheduleIn(BaseModel):
    daily: bool
    weekly: bool


class FacetCollection(BaseModel):
    slug: str
    title: str
    count: int


class FacetsOut(BaseModel):
    total: int  # products matching the current filters
    total_all: int
    collections: list[FacetCollection]
    price_min: Decimal | None
    price_max: Decimal | None
    on_sale_count: int
    in_stock_count: int


class StoreDeleteIn(BaseModel):
    confirm: str  # must equal the store's address (slug)


class PublicStore(ORM):
    id: UUID
    name: str
    slug: str
    currency: str
    theme: dict
    logo_url: str | None = None
    shipping_fee: Decimal = Decimal("0")
    free_shipping_over: Decimal | None = None
    payment_mode: Literal["cod", "khalti", "both"] = "cod"


class MemberInvite(BaseModel):
    email: EmailStr
    role: Role


class MemberOut(BaseModel):
    user_id: UUID
    email: EmailStr
    full_name: str
    role: Role
    joined_at: datetime | None = None


class MemberRoleIn(BaseModel):
    role: Role


class InvitationOut(BaseModel):
    id: UUID
    email: str
    role: Role
    status: str  # pending | expired | accepted | declined | revoked
    created_at: datetime
    expires_at: datetime
    last_sent_at: datetime | None = None
    send_count: int = 0
    email_error: str | None = None
    invited_by_name: str | None = None
    link: str | None = None  # only right after it is created or resent: the server keeps just a hash


class AddMemberOut(BaseModel):
    """POST /store/members: existing accounts are added at once, everyone else is invited."""
    kind: str  # "added" | "invited"
    member: MemberOut | None = None
    invitation: InvitationOut | None = None
    email_sent: bool = False


class InvitePublicOut(BaseModel):
    store_name: str
    inviter_name: str | None
    email: str
    role: Role
    status: str
    expires_at: datetime
    account_exists: bool


class MyInviteOut(BaseModel):
    id: UUID
    store_name: str
    inviter_name: str | None
    role: Role
    expires_at: datetime


class InviteRegisterIn(BaseModel):
    full_name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=8, max_length=128)


class InviteAcceptedOut(BaseModel):
    store_id: UUID
    access_token: str | None = None  # set when the account was created from the link


# catalogue
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
Money = Field(ge=0, max_digits=12, decimal_places=2)


def _clean_tags(v: list[str]) -> list[str]:
    out: list[str] = []
    for t in v:
        t = " ".join(str(t).split()).lower()[:40]
        if t and t not in out:
            out.append(t)
    return out[:20]


def _check_slug(v: str | None) -> str | None:
    if v is not None and not SLUG_RE.match(v):
        raise ValueError("slug must be lowercase letters, digits and hyphens")
    return v


class VariantIn(BaseModel):
    id: UUID | None = None  # set when updating an existing variant through PATCH /products/{id}
    sku: str = Field(min_length=1, max_length=64)
    title: str = Field("Default", min_length=1, max_length=120)
    price: Decimal = Money
    compare_at_price: Decimal | None = Field(None, ge=0, max_digits=12, decimal_places=2)
    cost_price: Decimal | None = Field(None, ge=0, max_digits=12, decimal_places=2)
    options: dict = {}
    on_hand: int = Field(0, ge=0)
    track_inventory: bool = True

    @field_validator("sku", "title")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("cannot be blank")
        return v

    @field_validator("compare_at_price")
    @classmethod
    def _sale(cls, v, info):
        price = info.data.get("price")
        if v is not None and price is not None and v <= price:
            raise ValueError("regular price must be higher than the sale price")
        return v


def _cents(d: Decimal | None) -> Decimal | None:
    return None if d is None else Decimal(d).quantize(Decimal("0.01"))


class VariantOut(ORM):
    id: UUID
    sku: str
    title: str
    price: Decimal
    compare_at_price: Decimal | None = None
    cost_price: Decimal | None = None
    options: dict
    on_hand: int = 0
    reserved: int = 0
    track_inventory: bool = True

    @classmethod
    def from_variant(cls, v, private: bool = True) -> "VariantOut":
        inv = v.inventory
        return cls(
            id=v.id, sku=v.sku, title=v.title, price=_cents(v.price), compare_at_price=_cents(v.compare_at_price),
            cost_price=_cents(v.cost_price) if private else None, options=v.options,
            on_hand=inv.on_hand if inv else 0, reserved=inv.reserved if inv else 0,
            track_inventory=inv.track_inventory if inv else False,
        )


class ProductCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    slug: str | None = None
    short_description: str = Field("", max_length=300)
    description: str = ""
    brand: str = Field("", max_length=120)
    tags: list[str] = []
    featured: bool = False
    status: ProductStatus = ProductStatus.draft
    images: list[str] = Field([], max_length=12)
    collection_ids: list[UUID] = []
    variants: list[VariantIn] = Field(min_length=1, max_length=100)

    _slug = field_validator("slug")(classmethod(lambda cls, v: _check_slug(v)))
    _tags = field_validator("tags")(classmethod(lambda cls, v: _clean_tags(v)))


class ProductUpdate(BaseModel):
    """Every field is optional; only the ones sent change. `variants`, when sent, is the full list:
    items with an id are updated, items without are added, and missing ones are removed."""
    title: str | None = Field(None, min_length=1, max_length=200)
    slug: str | None = None
    short_description: str | None = Field(None, max_length=300)
    description: str | None = None
    brand: str | None = Field(None, max_length=120)
    tags: list[str] | None = None
    featured: bool | None = None
    status: ProductStatus | None = None
    images: list[str] | None = Field(None, max_length=12)
    collection_ids: list[UUID] | None = None
    variants: list[VariantIn] | None = Field(None, min_length=1, max_length=100)

    _slug = field_validator("slug")(classmethod(lambda cls, v: _check_slug(v)))
    _tags = field_validator("tags")(classmethod(lambda cls, v: None if v is None else _clean_tags(v)))


class ProductOut(BaseModel):
    id: UUID
    title: str
    slug: str
    short_description: str = ""
    description: str
    brand: str = ""
    tags: list[str] = []
    featured: bool = False
    status: ProductStatus
    images: list
    collection_ids: list[UUID]
    variants: list[VariantOut]
    created_at: datetime
    updated_at: datetime | None = None

    @classmethod
    def from_product(cls, p, private: bool = True) -> "ProductOut":
        return cls(
            id=p.id, title=p.title, slug=p.slug, short_description=p.short_description, description=p.description,
            brand=p.brand, tags=p.tags or [], featured=p.featured, status=p.status, images=p.images,
            collection_ids=[c.id for c in p.collections],
            variants=[VariantOut.from_variant(v, private) for v in p.variants],
            created_at=p.created_at, updated_at=p.updated_at,
        )


class StorefrontCardVariant(BaseModel):
    id: UUID
    price: Decimal
    on_hand: int
    reserved: int
    track_inventory: bool


class StorefrontCardOut(BaseModel):
    """Only the fields required to render a public product card."""
    id: UUID
    title: str
    slug: str
    images: list[str]
    variants: list[StorefrontCardVariant]

    @classmethod
    def from_product(cls, p) -> "StorefrontCardOut":
        return cls(
            id=p.id,
            title=p.title,
            slug=p.slug,
            images=p.images or [],
            variants=[StorefrontCardVariant(
                id=v.id,
                price=v.price,
                on_hand=v.inventory.on_hand if v.inventory else 0,
                reserved=v.inventory.reserved if v.inventory else 0,
                track_inventory=v.inventory.track_inventory if v.inventory else False,
            ) for v in p.variants],
        )


class ProductPage(BaseModel):
    items: list[ProductOut]
    total: int
    counts: dict[str, int]  # products per status, ignoring the other filters (for the tabs)
    brands: list[str]
    tags: list[str]


class BulkAction(BaseModel):
    ids: list[UUID] = Field(min_length=1, max_length=200)
    action: str = Field(pattern="^(publish|draft|archive|feature|unfeature|delete)$")


class StockUpdate(BaseModel):
    on_hand: int = Field(ge=0)
    track_inventory: bool | None = None


class CollectionIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    slug: str | None = None


class PublicCollectionOut(ORM):
    """A category as the storefront shows it: no counts."""
    id: UUID
    title: str
    slug: str


class CollectionOut(PublicCollectionOut):
    products: int = 0  # products in it that aren't archived
    published: int = 0  # of those, the ones customers can see


class CollectionPatch(BaseModel):
    title: str = Field(min_length=1, max_length=120)


# cart & orders
class CartItemIn(BaseModel):
    variant_id: UUID
    quantity: int = Field(ge=0, le=99)


class CartLine(BaseModel):
    variant_id: UUID
    product_title: str
    product_slug: str
    variant_title: str
    image: str | None
    unit_price: Decimal
    quantity: int
    line_total: Decimal
    available: int | None  # None = not tracked
    ok: bool


class CartOut(BaseModel):
    token: str
    lines: list[CartLine]
    subtotal: Decimal
    discount: Decimal = Decimal("0")
    shipping: Decimal
    total: Decimal
    free_shipping_over: Decimal | None = None
    count: int
    coupon_code: str | None = None  # the code applied to this cart, if any
    coupon_note: str | None = None  # what it gives ("10% off"), or why it stopped working
    coupon_ok: bool = True


class CouponCodeIn(BaseModel):
    code: str = Field(min_length=1, max_length=40)


class CheckoutIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    phone: str
    email: EmailStr | None = None
    address: str = Field(min_length=3, max_length=300)
    city: str = Field(min_length=2, max_length=80)
    notes: str = Field("", max_length=500)
    payment_method: Literal["cod", "khalti"] = "cod"

    @field_validator("phone")
    @classmethod
    def _phone(cls, v):
        digits = re.sub(r"[\s\-()]", "", v)
        if not re.fullmatch(r"\+?\d{7,15}", digits):
            raise ValueError("Enter a phone number with 7 to 15 digits")
        return digits


class OrderItemOut(ORM):
    product_title: str
    variant_title: str
    sku: str
    image: str | None
    unit_price: Decimal
    quantity: int
    line_total: Decimal


class OrderOut(ORM):
    id: UUID
    number: int
    status: OrderStatus
    payment_status: PaymentStatus
    payment_method: str = "cod"
    customer_name: str
    phone: str
    email: str | None
    address: str
    city: str
    notes: str
    subtotal: Decimal
    discount: Decimal = Decimal("0")
    coupon_code: str | None = None
    shipping: Decimal
    total: Decimal
    created_at: datetime
    items: list[OrderItemOut]


class StatusIn(BaseModel):
    status: OrderStatus


class TrackIn(BaseModel):
    visitor: str = Field(min_length=8, max_length=40, pattern=r"^[A-Za-z0-9-]+$")
    path: str = Field(min_length=1, max_length=300, pattern=r"^/[^\s?#]*$")


class PlanIn(BaseModel):
    """Create or edit a plan. Limits: a number, or null for unlimited. Features: name → on/off."""
    code: str = Field(..., pattern=r"^[a-z0-9-]{2,40}$")
    name: str = Field(..., min_length=2, max_length=80)
    description: str = Field("", max_length=300)
    price_monthly: Decimal = Field(Decimal("0"), ge=0, max_digits=12, decimal_places=2)
    limits: dict[str, int | None] = {}
    features: dict[str, bool] = {}
    is_default: bool = False
    is_active: bool = True
    sort: int = 0


class PlanPatch(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=80)
    description: str | None = Field(None, max_length=300)
    price_monthly: Decimal | None = Field(None, ge=0, max_digits=12, decimal_places=2)
    limits: dict[str, int | None] | None = None
    features: dict[str, bool] | None = None
    is_default: bool | None = None
    is_active: bool | None = None
    sort: int | None = None


class StorePlanIn(BaseModel):
    """Assign a plan to a store. plan_id null = the default plan; expires_at null = never expires."""
    plan_id: UUID | None = None
    expires_at: datetime | None = None
    feature_overrides: dict[str, bool] = {}


class AdminUserPatch(BaseModel):
    is_active: bool | None = None
    is_platform_admin: bool | None = None


class PlatformSettingsIn(BaseModel):
    signups_open: bool = True
    auto_approve_stores: bool = True
    reserved_slugs: list[str] = Field(default_factory=list, max_length=500)
    announcement: str = Field("", max_length=300)
    announcement_tone: Literal["info", "warning"] = "info"
    payments_enabled: bool = False
    khalti_enabled: bool = False
    esewa_enabled: bool = False


class PaymentStartIn(BaseModel):
    plan_id: UUID
    provider: Literal["khalti", "esewa"]


class ManualPaymentIn(BaseModel):
    tenant_id: UUID
    plan_id: UUID
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    term_months: int = Field(default=1, ge=1, le=24)
    reference: str = Field(min_length=3, max_length=160, pattern=r"^[A-Za-z0-9][A-Za-z0-9._/-]{2,159}$")
    note: str = Field(default="", max_length=300)
