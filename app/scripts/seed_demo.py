"""Fill one store with realistic demo data: products (with generated photos), customers, orders, visits.

    python -m app.scripts.seed_demo urban-cart            # seed
    python -m app.scripts.seed_demo urban-cart --dry-run  # run everything, then roll back (no uploads)

Only adds rows to the given store. Orders go through the real cart -> checkout -> status code paths,
so stock reservations, totals and order numbers are exactly what real customers would produce.
Everything runs in one transaction: if anything fails, nothing is written.
Every SKU starts with UC-, and the script refuses to run twice on the same store.
"""
import asyncio
import io
import math
import random
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from fastapi import HTTPException, UploadFile
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from sqlalchemy import select

from app.core.database import SessionLocal
from app.core.tenancy import bypass_rls, set_tenant
from app.models import Tenant
from app.models.catalog import ProductStatus, ProductVariant
from app.models.orders import Order, OrderStatus, PageView
from app.schemas import CheckoutIn, ProductCreate, VariantIn
from app.services import catalog, commerce, media

rng = random.Random(20261210)  # deterministic: the same run produces the same shop
PREFIX = "UC-"

# --------------------------------------------------------------------------- catalogue
# (title, shape, colours (main, accent, bg), price, sizes, description, status, stock per size)
SIZES = ["S", "M", "L", "XL"]
WAIST = ["28", "30", "32", "34"]
PRODUCTS = [
    ("Himalayan Hemp Hoodie", "hoodie", ("#2d3370", "#F2A900", "#e8eaf6"), 3200, SIZES, "Heavyweight hoodie in a hemp-cotton blend. Brushed inside, roomy hood, kangaroo pocket.", "published", [8, 12, 9, 2]),
    ("Dhaka Pattern Tee", "tee", ("#b8145a", "#ffffff", "#fde3ee"), 1450, SIZES, "Soft cotton tee with a woven Dhaka-inspired band across the chest.", "published", [15, 22, 18, 10]),
    ("Classic Cotton Kurta", "kurta", ("#f4efe6", "#b8145a", "#fff1cc"), 2200, SIZES, "Breathable everyday kurta with side slits and a mandarin collar.", "published", [10, 14, 12, 6]),
    ("Pashmina Wrap Scarf", "scarf", ("#c2410c", "#fde3ee", "#fff7ed"), 4500, None, "Hand-finished pashmina blend wrap. Warm without the weight.", "published", 3),
    ("Kathmandu Graphic Tee", "tee", ("#14183a", "#F2A900", "#ecedf4"), 1650, SIZES, "Oversized fit, screen-printed skyline. Pre-shrunk cotton.", "published", [12, 20, 16, 8]),
    ("Urban Cargo Pants", "pants", ("#4d5b3a", "#2f3a22", "#eef2e6"), 2800, WAIST, "Relaxed cargo pants with six pockets and an adjustable hem.", "published", [6, 10, 11, 5]),
    ("Everyday Canvas Tote", "tote", ("#e9dcc3", "#14183a", "#f6f1e7"), 1200, None, "Thick canvas tote with an inner zip pocket. Fits a laptop.", "published", 25),
    ("Dhaka Topi", "topi", ("#7a1f2b", "#F2A900", "#fde3ee"), 850, None, "Traditional Dhaka topi in a classic weave. One size.", "published", 18),
    ("Felt Beanie", "beanie", ("#0e5a8a", "#ffffff", "#e0f2fe"), 950, None, "Handmade felted wool beanie from Kathmandu valley makers.", "published", 14),
    ("Washed Denim Jacket", "jacket", ("#3b5b8c", "#d9e3f0", "#e8eef7"), 4800, SIZES, "Stone-washed denim jacket with copper buttons. Gets better with age.", "published", [4, 7, 6, 3]),
    ("Linen Camp Shirt", "shirt", ("#e7d8b8", "#8a6d3b", "#faf6ec"), 2400, SIZES, "Airy linen shirt with a camp collar. Made for Kathmandu summers.", "published", [7, 9, 9, 4]),
    ("Woolen Socks, 3 pack", "socks", ("#6d28d9", "#F2A900", "#ede9fe"), 600, None, "Thick woolen socks in three colours. Warm enough for Nagarkot nights.", "published", 4),
    ("Canvas Sling Bag", "sling", ("#1f7a4d", "#dcf3e7", "#e9f7ef"), 1800, None, "Compact sling bag with two zip compartments and a padded strap.", "published", 12),
    ("Everyday Track Pants", "pants", ("#14183a", "#ffffff", "#ecedf4"), 2100, SIZES, "Tapered track pants with side stripes and zip pockets.", "published", [8, 12, 10, 6]),
    ("Quilted Bomber Jacket", "jacket", ("#1e2352", "#F2A900", "#ecedf4"), 5200, SIZES, "Quilted bomber with ribbed cuffs. Coming this winter.", "draft", [5, 5, 5, 5]),
    ("Embroidered Cap", "cap", ("#b8145a", "#F2A900", "#fde3ee"), 1100, None, "Six-panel cap with Devanagari embroidery. Adjustable strap.", "draft", 10),
]

# --------------------------------------------------------------------------- customers
CUSTOMERS = [
    ("Aarati Shrestha", "Baneshwor, Ward 10", "Kathmandu"), ("Bibek Thapa", "Lakeside Road", "Pokhara"),
    ("Sita Gurung", "Jawalakhel", "Lalitpur"), ("Rohan Maharjan", "Kirtipur, Ward 3", "Kathmandu"),
    ("Pratiksha Rai", "Dharan Road, Ward 4", "Dharan"), ("Nischal Karki", "Suryabinayak", "Bhaktapur"),
    ("Anisha Tamang", "Boudha, Ward 6", "Kathmandu"), ("Sujan Adhikari", "Traffic Chowk", "Butwal"),
    ("Kritika Joshi", "Pulchowk", "Lalitpur"), ("Aayush Poudel", "Chabahil", "Kathmandu"),
    ("Manisha Bhandari", "Mahendrapool", "Pokhara"), ("Prabin Lama", "Thamel", "Kathmandu"),
    ("Srijana KC", "Bharatpur Heights", "Chitwan"), ("Dipesh Shah", "Main Road", "Biratnagar"),
    ("Rachana Magar", "Dudhpati", "Bhaktapur"), ("Kiran Basnet", "Koteshwor", "Kathmandu"),
    ("Sabina Dahal", "Sanepa", "Lalitpur"), ("Ujjwal Neupane", "New Road", "Pokhara"),
    ("Pooja Chaudhary", "Hospital Road", "Dhangadhi"), ("Saurav Bhattarai", "Maharajgunj", "Kathmandu"),
    ("Nirmala Sapkota", "Imadol", "Lalitpur"), ("Ashish Yadav", "Station Road", "Janakpur"),
    ("Bandana Pandey", "Kalanki", "Kathmandu"), ("Rajesh Khadka", "Hetauda Bazaar", "Hetauda"),
    ("Smriti Pradhan", "Lazimpat", "Kathmandu"),
]
NOTES = ["", "", "", "", "Please call before delivery.", "Deliver after 5 pm please.", "Gift wrap if possible 🙏",
         "Leave with the guard if I'm not home.", "Office address, ask for me at reception."]

# --------------------------------------------------------------------------- photos
def _font(size: int):
    for name in ("arialbd.ttf", "Arial Bold.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _shade(hex_: str, f: float) -> tuple[int, int, int]:
    r, g, b = (int(hex_[i:i + 2], 16) for i in (1, 3, 5))
    if f < 1:
        return int(r * f), int(g * f), int(b * f)
    return int(r + (255 - r) * (f - 1)), int(g + (255 - g) * (f - 1)), int(b + (255 - b) * (f - 1))


def _garment(d: ImageDraw.ImageDraw, shape: str, main: str, accent: str, S: int):
    """Flat product illustration centred in an S x S canvas."""
    c = S / 2
    m, a, dk = main, accent, _shade(main, 0.78)
    u = S / 100  # 1% of the canvas

    def poly(points, fill):
        d.polygon([(c + x * u, y * u) for x, y in points], fill=fill)

    if shape in ("tee", "hoodie", "kurta", "jacket", "shirt"):
        bottom = 92 if shape == "kurta" else 80
        body = [(-22, 26), (-36, 32), (-44, 50), (-33, 56), (-26, 46), (-26, bottom), (26, bottom), (26, 46), (33, 56), (44, 50), (36, 32), (22, 26)]
        if shape in ("hoodie", "jacket"):  # long sleeves
            body = [(-22, 26), (-36, 32), (-46, 74), (-36, 77), (-26, 50), (-26, 82), (26, 82), (26, 50), (36, 77), (46, 74), (36, 32), (22, 26)]
        poly(body, m)
        if shape == "hoodie":
            d.ellipse([c - 15 * u, 16 * u, c + 15 * u, 38 * u], fill=dk)
            d.ellipse([c - 9 * u, 22 * u, c + 9 * u, 36 * u], fill=_shade(main, 0.6))
            d.rounded_rectangle([c - 15 * u, 58 * u, c + 15 * u, 72 * u], radius=3 * u, fill=dk)
            d.line([c - 4 * u, 36 * u, c - 5 * u, 50 * u], fill=a, width=int(1.2 * u))
            d.line([c + 4 * u, 36 * u, c + 5 * u, 50 * u], fill=a, width=int(1.2 * u))
        elif shape == "jacket":
            d.line([c, 28 * u, c, 82 * u], fill=a, width=int(1.4 * u))
            poly([(-10, 26), (0, 40), (10, 26), (5, 25), (0, 32), (-5, 25)], dk)
            for y in (44, 56, 68):
                d.ellipse([c + 3 * u, y * u, c + 6 * u, (y + 3) * u], fill=a)
            d.rectangle([c - 26 * u, 76 * u, c + 26 * u, 82 * u], fill=dk)
        elif shape == "shirt":
            poly([(-11, 25), (0, 36), (11, 25), (6, 23), (0, 30), (-6, 23)], dk)
            d.line([c, 30 * u, c, 80 * u], fill=dk, width=int(0.8 * u))
            for y in (40, 50, 60, 70):
                d.ellipse([c - 1.4 * u, y * u, c + 1.4 * u, (y + 2.8) * u], fill=a)
            d.rectangle([c + 10 * u, 40 * u, c + 20 * u, 50 * u], outline=dk, width=int(0.7 * u))
        elif shape == "kurta":
            d.rounded_rectangle([c - 3 * u, 24 * u, c + 3 * u, 46 * u], radius=u, fill=a)
            for y in range(28, 46, 5):
                d.ellipse([c - u, y * u, c + u, (y + 2) * u], fill=m)
            d.line([c - 26 * u, 84 * u, c + 26 * u, 84 * u], fill=a, width=int(1.3 * u))
        else:  # tee
            d.ellipse([c - 9 * u, 22 * u, c + 9 * u, 31 * u], fill=_shade(main, 0.6))
            band_y = 44
            d.rectangle([c - 26 * u, band_y * u, c + 26 * u, (band_y + 9) * u], fill=a)
            for i in range(-24, 26, 6):  # little dhaka-ish triangles
                poly([(i, band_y + 1), (i + 3, band_y + 8), (i + 6, band_y + 1)], m)
    elif shape == "pants":
        poly([(-22, 18), (22, 18), (26, 88), (8, 88), (0, 40), (-8, 88), (-26, 88)], m)
        d.rectangle([c - 22 * u, 18 * u, c + 22 * u, 25 * u], fill=dk)
        d.rectangle([c - 24 * u, 50 * u, c - 14 * u, 62 * u], fill=dk)
        d.rectangle([c + 14 * u, 50 * u, c + 24 * u, 62 * u], fill=dk)
        d.line([c - 23 * u, 26 * u, c - 25 * u, 86 * u], fill=a, width=int(1.2 * u))
        d.line([c + 23 * u, 26 * u, c + 25 * u, 86 * u], fill=a, width=int(1.2 * u))
    elif shape == "scarf":
        poly([(-30, 20), (30, 20), (34, 34), (-34, 34)], m)
        poly([(-12, 30), (4, 30), (0, 88), (-16, 88)], dk)
        poly([(4, 30), (20, 30), (22, 80), (6, 80)], m)
        for x in range(-16, 1, 3):
            d.line([c + x * u, 88 * u, c + x * u, 93 * u], fill=m, width=int(0.8 * u))
        for y in (40, 52, 64, 76):
            d.line([c - 14 * u, y * u, c + 0 * u, y * u], fill=a, width=int(1.1 * u))
    elif shape in ("tote", "sling"):
        if shape == "tote":
            d.arc([c - 16 * u, 10 * u, c + 16 * u, 46 * u], 180, 360, fill=dk, width=int(3 * u))
            poly([(-28, 30), (28, 30), (32, 86), (-32, 86)], m)
            d.rounded_rectangle([c - 14 * u, 48 * u, c + 14 * u, 66 * u], radius=2 * u, outline=a, width=int(1.2 * u))
            d.text((c, 57 * u), "KTM", fill=a, font=_font(int(8 * u)), anchor="mm")
        else:
            d.line([c - 30 * u, 12 * u, c + 22 * u, 52 * u], fill=dk, width=int(4 * u))
            d.rounded_rectangle([c - 22 * u, 44 * u, c + 26 * u, 82 * u], radius=10 * u, fill=m)
            d.line([c - 16 * u, 56 * u, c + 20 * u, 56 * u], fill=a, width=int(1.2 * u))
            d.line([c - 16 * u, 68 * u, c + 20 * u, 68 * u], fill=a, width=int(1.2 * u))
    elif shape == "topi":
        poly([(-30, 70), (30, 70), (24, 34), (-24, 40)], m)
        for i, y in enumerate(range(44, 70, 6)):
            d.line([c - 26 * u, y * u, c + 26 * u, (y - 2) * u], fill=a if i % 2 else dk, width=int(1.5 * u))
        d.rectangle([c - 30 * u, 66 * u, c + 30 * u, 72 * u], fill=dk)
    elif shape == "beanie":
        d.pieslice([c - 28 * u, 26 * u, c + 28 * u, 90 * u], 180, 360, fill=m)
        d.rounded_rectangle([c - 30 * u, 56 * u, c + 30 * u, 72 * u], radius=3 * u, fill=dk)
        for x in range(-26, 28, 6):
            d.line([c + x * u, 58 * u, c + x * u, 70 * u], fill=_shade(main, 0.65), width=int(1.2 * u))
        d.ellipse([c - 8 * u, 16 * u, c + 8 * u, 32 * u], fill=a)
    elif shape == "cap":
        d.pieslice([c - 26 * u, 30 * u, c + 26 * u, 82 * u], 180, 360, fill=m)
        poly([(-4, 56), (40, 56), (34, 64), (-4, 62)], dk)
        d.ellipse([c - 3 * u, 28 * u, c + 3 * u, 34 * u], fill=a)
        d.text((c - 6 * u, 47 * u), "KTM", fill=a, font=_font(int(7 * u)), anchor="mm")
    elif shape == "socks":
        for i, col in enumerate((main, accent, _shade(main, 1.45))):
            ox = (i - 1) * 20
            poly([(ox - 7, 18), (ox + 7, 18), (ox + 7, 66), (ox + 16, 76), (ox + 12, 86), (ox - 4, 80), (ox - 7, 70)], col)
            d.rectangle([c + (ox - 7) * u, 18 * u, c + (ox + 7) * u, 26 * u], fill=dk)


def product_photo(title: str, shape: str, main: str, accent: str, bg: str, angle: int = 0) -> bytes:
    S = 1000
    img = Image.new("RGB", (S, S), bg)
    # soft radial light
    glow = Image.new("L", (S, S), 0)
    ImageDraw.Draw(glow).ellipse([S * 0.1, S * 0.05, S * 0.9, S * 0.85], fill=90)
    glow = glow.filter(ImageFilter.GaussianBlur(S * 0.12))
    img.paste(Image.new("RGB", (S, S), "#ffffff"), (0, 0), glow)
    # garment on its own layer, so we can drop a shadow and rotate the second photo
    layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    _garment(ImageDraw.Draw(layer), shape, main, accent, S)
    if angle:
        layer = layer.rotate(angle, resample=Image.BICUBIC, center=(S / 2, S / 2))
    shadow = Image.new("RGBA", (S, S), (20, 24, 58, 0))
    alpha = layer.split()[3].point(lambda v: 70 if v else 0)
    shadow.putalpha(alpha)
    shadow = shadow.filter(ImageFilter.GaussianBlur(S * 0.02))
    img.paste(shadow, (int(S * 0.015), int(S * 0.03)), shadow)
    img.paste(layer, (0, 0), layer)
    # small label
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([S * 0.05, S * 0.9, S * 0.05 + 22 + len(title) * 15, S * 0.96], radius=18, fill=(255, 255, 255))
    d.text((S * 0.05 + 11, S * 0.93), title.upper(), fill=(20, 24, 58), font=_font(24), anchor="lm")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


async def upload(tenant_id, png: bytes, name: str) -> str:
    return await media.save_image(tenant_id, UploadFile(file=io.BytesIO(png), filename=name))


# --------------------------------------------------------------------------- seed
def phone() -> str:
    return "98" + "".join(str(rng.randint(0, 9)) for _ in range(8))


async def main(slug: str, dry: bool) -> None:
    async with SessionLocal() as db:
        async with bypass_rls(db):
            tenant = (await db.execute(select(Tenant).where(Tenant.slug == slug))).scalar_one_or_none()
        if not tenant:
            sys.exit(f"No store with address '{slug}'")
        await set_tenant(db, tenant.id)
        if (await db.execute(select(ProductVariant.id).where(ProductVariant.sku.like(f"{PREFIX}%")).limit(1))).first():
            sys.exit(f"{tenant.name} already has {PREFIX} products: demo data was seeded before. Nothing changed.")

        print(f"Seeding {tenant.name} ({tenant.id}){' [DRY RUN]' if dry else ''}")

        # ---- products
        products = []
        for n, (title, shape, (main_c, acc, bg), price, sizes, desc, status, stock) in enumerate(PRODUCTS, 1):
            images: list[str] = []
            if not dry:
                images = [await upload(tenant.id, product_photo(title, shape, main_c, acc, bg), f"{n}a.png"),
                          await upload(tenant.id, product_photo(title, shape, main_c, acc, bg, angle=-8), f"{n}b.png")]
            code = f"{PREFIX}{n:02d}"
            variants = ([VariantIn(sku=f"{code}-{s}", title=s, price=Decimal(price), options={"Size": s}, on_hand=q) for s, q in zip(sizes, stock)]
                        if sizes else [VariantIn(sku=code, price=Decimal(price), on_hand=stock)])
            p = await catalog.create_product(db, ProductCreate(title=title, description=desc, status=ProductStatus(status), images=images, variants=variants))
            products.append(p)
            print(f"  product  {title:<28} {len(variants)} variant(s){'  (draft)' if status == 'draft' else ''}")

        # Give the catalogue enough stock to take a month of orders; the low-stock items stay low on purpose.
        sellable = [v for p in products if p.status == ProductStatus.published for v in p.variants]

        # ---- customers: a few loyal regulars, most buy once or twice
        people = [(name, phone(), addr, city, f"{name.split()[0].lower()}{rng.randint(10, 99)}@example.com" if rng.random() < 0.45 else None)
                  for name, addr, city in CUSTOMERS]
        weights = [6, 5, 4] + [2] * 6 + [1] * (len(people) - 9)

        # ---- orders over the last 30 days
        now = datetime.now(timezone.utc)
        placed = []
        for _ in range(46):
            age_days = min(29.9, rng.expovariate(1 / 11))  # more recent orders than old ones
            when = now - timedelta(days=age_days, hours=rng.randint(0, 6), minutes=rng.randint(0, 59))
            name, ph, addr, city, email = rng.choices(people, weights)[0]
            cart = await commerce.create_cart(db, tenant.id)
            for v in rng.sample(sellable, k=rng.choices([1, 2, 3], [60, 30, 10])[0]):
                try:
                    await commerce.set_quantity(db, cart, v.id, rng.choices([1, 2], [85, 15])[0])
                except HTTPException:
                    pass  # sold out: a real customer would skip it too
            try:
                order = await commerce.place_order(db, tenant, cart, CheckoutIn(
                    name=name, phone=ph, email=email, address=addr, city=city, notes=rng.choice(NOTES)))
            except HTTPException:
                continue
            # Older orders have moved further along, the way a real shop's would.
            if age_days > 6:
                path = rng.choices([[OrderStatus.confirmed, OrderStatus.out_for_delivery, OrderStatus.delivered], [OrderStatus.cancelled], [OrderStatus.confirmed, OrderStatus.cancelled]], [84, 9, 7])[0]
            elif age_days > 2:
                path = rng.choice([[OrderStatus.confirmed], [OrderStatus.confirmed, OrderStatus.out_for_delivery], [OrderStatus.confirmed, OrderStatus.out_for_delivery, OrderStatus.delivered]])
            else:
                path = rng.choices([[], [OrderStatus.confirmed]], [75, 25])[0]
            for st in path:
                await commerce.change_status(db, order, st)
            order.created_at = when
            order.updated_at = when + timedelta(days=min(age_days, len(path) * 0.8), hours=1)
            placed.append(order)
        await db.flush()

        # ---- storefront visits (what Analytics counts)
        slugs = [p.slug for p in products if p.status == ProductStatus.published]
        views = []
        for day in range(30):
            base = 28 + 14 * math.sin(day / 4.5) + (12 if (now - timedelta(days=day)).weekday() in (4, 5) else 0)
            for _ in range(max(6, int(rng.gauss(base, 6)))):
                vid = f"demo-{rng.getrandbits(48):012x}"
                t0 = now - timedelta(days=day, hours=rng.randint(0, 23), minutes=rng.randint(0, 59))
                pages = ["/"] + [f"/products/{rng.choice(slugs)}" for _ in range(rng.choices([0, 1, 2, 3], [25, 40, 25, 10])[0])]
                views += [PageView(tenant_id=tenant.id, visitor_id=vid, path=pth, created_at=t0 + timedelta(minutes=i * 2)) for i, pth in enumerate(pages)]
        db.add_all(views)
        await db.flush()

        counts = {s: sum(o.status == s for o in placed) for s in OrderStatus}
        print(f"  orders   {len(placed)}  " + ", ".join(f"{s.value}={n}" for s, n in counts.items()))
        print(f"  customers {len({o.phone for o in placed})} unique")
        print(f"  visits   {len(views)} page views")
        if dry:
            await db.rollback()
            print("Dry run: rolled back, nothing written.")
        else:
            await db.commit()
            print("Done. Remove later by deleting this store's products with SKU starting UC-, orders "
                  f"#{min(o.number for o in placed)}-#{max(o.number for o in placed)}, and page views whose visitor_id starts with 'demo-'.")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        sys.exit(__doc__)
    asyncio.run(main(args[0], "--dry-run" in sys.argv))
