"""Data shapes shared across the closet builder."""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field

Category = Literal[
    "Tops",
    "Bottoms",
    "Dresses",
    "Outerwear",
    "Activewear",
    "Loungewear & Sleepwear",
    "Swimwear",
    "Shoes",
    "Bags",
    "Accessories",
    "Jewelry",
    "Other",
]

CATEGORIES: List[str] = list(Category.__args__)  # type: ignore[attr-defined]


# ---------- What Claude returns ----------


class EmailItem(BaseModel):
    name: str = Field(description="Short product name, e.g. 'Ribbed Tank Top'")
    category: Category
    brand: Optional[str] = None
    color: Optional[str] = None
    size: Optional[str] = None
    price: Optional[float] = Field(None, description="Price paid per item, in the order's currency")
    currency: Optional[str] = None
    quantity: int = 1
    image_url: Optional[str] = Field(
        None, description="Exact URL from the provided image list that shows this product, if any"
    )


class EmailExtraction(BaseModel):
    is_clothing_order: bool = Field(
        description="True only if this email confirms a purchase, shipment, or return of clothing, shoes, bags, or accessories"
    )
    kind: Literal["purchase", "return", "other"]
    retailer: Optional[str] = None
    order_number: Optional[str] = None
    items: List[EmailItem] = []


class BoundingBox(BaseModel):
    x1: int
    y1: int
    x2: int
    y2: int


class PhotoItem(BaseModel):
    name: str = Field(description="Descriptive name, e.g. 'Cropped Denim Jacket'")
    category: Category
    color: Optional[str] = None
    brand: Optional[str] = Field(None, description="Only if a logo or label is clearly visible")
    pattern: Optional[str] = None
    material: Optional[str] = None
    box: BoundingBox = Field(description="Pixel box around the item in the image")


class PhotoExtraction(BaseModel):
    owner_visible: bool = Field(description="True if the closet owner appears in the photo")
    items: List[PhotoItem] = []


class MergeGroup(BaseModel):
    member_ids: List[str] = Field(description="IDs of sightings that are the same physical item")
    name: str
    category: Category
    brand: Optional[str] = None
    color: Optional[str] = None


class MergeResult(BaseModel):
    groups: List[MergeGroup]


# ---------- What we store ----------


class Sighting(BaseModel):
    """One time we saw an item: a line in an order email, or an item in a photo."""

    id: str
    source: Literal["email", "photo"]
    name: str
    category: str
    brand: Optional[str] = None
    color: Optional[str] = None
    size: Optional[str] = None
    price: Optional[float] = None
    currency: Optional[str] = None
    date: Optional[str] = None  # ISO date
    retailer: Optional[str] = None
    order_number: Optional[str] = None
    account: Optional[str] = None
    image: Optional[str] = None  # local path under data/images, relative to data/
    image_url: Optional[str] = None  # remote product image (email)
    returned: bool = False
    pattern: Optional[str] = None
    material: Optional[str] = None
    origin: Optional[str] = None  # email subject or photo filename


class ClosetItem(BaseModel):
    id: str
    name: str
    category: str
    brand: Optional[str] = None
    color: Optional[str] = None
    size: Optional[str] = None
    price: Optional[float] = None
    currency: Optional[str] = None
    first_seen: Optional[str] = None
    last_seen: Optional[str] = None
    retailer: Optional[str] = None
    image: Optional[str] = None
    image_url: Optional[str] = None
    sources: List[str] = []  # "email", "photo"
    times_photographed: int = 0
    sighting_ids: List[str] = []
