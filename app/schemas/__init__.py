import re
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.models import ProductStatus, Role, StoreStatus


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


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


# stores
class StoreCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    slug: str


class StoreOut(ORM):
    id: UUID
    name: str
    slug: str
    status: StoreStatus
    currency: str
    theme: dict


class MyStoreOut(StoreOut):
    role: Role


class ThemeUpdate(BaseModel):
    theme: dict


class DomainCreate(BaseModel):
    host: str


class DomainOut(ORM):
    id: UUID
    host: str
    verified: bool
    verification_token: str


class PublicStore(ORM):
    id: UUID
    name: str
    slug: str
    currency: str
    theme: dict


class MemberInvite(BaseModel):
    email: EmailStr
    role: Role


class MemberOut(BaseModel):
    user_id: UUID
    email: EmailStr
    full_name: str
    role: Role


# catalogue
class VariantIn(BaseModel):
    sku: str = Field(min_length=1, max_length=64)
    title: str = "Default"
    price: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    options: dict = {}
    on_hand: int = Field(0, ge=0)
    track_inventory: bool = True


class VariantOut(ORM):
    id: UUID
    sku: str
    title: str
    price: Decimal
    options: dict
    on_hand: int = 0
    reserved: int = 0
    track_inventory: bool = True

    @classmethod
    def from_variant(cls, v) -> "VariantOut":
        inv = v.inventory
        return cls(
            id=v.id, sku=v.sku, title=v.title, price=v.price, options=v.options,
            on_hand=inv.on_hand if inv else 0, reserved=inv.reserved if inv else 0,
            track_inventory=inv.track_inventory if inv else False,
        )


class ProductCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    slug: str | None = None
    description: str = ""
    status: ProductStatus = ProductStatus.draft
    images: list[str] = []
    collection_ids: list[UUID] = []
    variants: list[VariantIn] = Field(min_length=1)

    @field_validator("slug")
    @classmethod
    def _slug(cls, v):
        if v is not None and not re.match(r"^[a-z0-9]+(?:-[a-z0-9]+)*$", v):
            raise ValueError("slug must be lowercase letters, digits and hyphens")
        return v


class ProductUpdate(BaseModel):
    title: str | None = None
    description: str | None = None
    status: ProductStatus | None = None
    images: list[str] | None = None
    collection_ids: list[UUID] | None = None


class ProductOut(BaseModel):
    id: UUID
    title: str
    slug: str
    description: str
    status: ProductStatus
    images: list
    collection_ids: list[UUID]
    variants: list[VariantOut]
    created_at: datetime

    @classmethod
    def from_product(cls, p) -> "ProductOut":
        return cls(
            id=p.id, title=p.title, slug=p.slug, description=p.description, status=p.status, images=p.images,
            collection_ids=[c.id for c in p.collections], variants=[VariantOut.from_variant(v) for v in p.variants],
            created_at=p.created_at,
        )


class StockUpdate(BaseModel):
    on_hand: int = Field(ge=0)
    track_inventory: bool | None = None


class CollectionIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    slug: str | None = None


class CollectionOut(ORM):
    id: UUID
    title: str
    slug: str
