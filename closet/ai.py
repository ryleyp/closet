"""All calls to Claude live here: reading order emails, spotting clothes in photos,
and merging duplicate sightings into single closet items."""

from __future__ import annotations

import base64
import json
import logging
from typing import List, Optional, Sequence, Tuple, Type, TypeVar

import anthropic
from pydantic import BaseModel

from .models import EmailExtraction, MergeResult, PhotoExtraction

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

DEFAULT_MODEL = "claude-opus-5-5"

# If Claude's safety classifier declines a request, the API re-runs it on a
# fallback model automatically. Remove these two lines to turn that off.
FALLBACK_BETA = "server-side-fallback-2026-07-01"
FALLBACKS = "default"


class Claude:
    def __init__(self, model: str = DEFAULT_MODEL):
        self.client = anthropic.Anthropic(max_retries=4)
        self.model = model

    def _parse(
        self,
        output_format: Type[T],
        content: list,
        system: str,
        effort: str = "low",
        max_tokens: int = 16000,
    ) -> Optional[T]:
        try:
            resp = self.client.beta.messages.parse(
                model=self.model,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": content}],
                output_format=output_format,
                output_config={"effort": effort},
                betas=[FALLBACK_BETA],
                fallbacks=FALLBACKS,
            )
        except anthropic.BadRequestError as e:
            log.warning("Claude rejected a request: %s", e)
            return None
        if resp.stop_reason == "refusal":
            log.info("Claude declined one item; skipping it.")
            return None
        if resp.stop_reason == "max_tokens":
            log.warning("Response was cut off; skipping it.")
            return None
        return resp.parsed_output

    # ---------------- Emails ----------------

    EMAIL_SYSTEM = (
        "You help someone build a catalog of the clothing they own by reading their "
        "order emails. Decide whether the email is a purchase confirmation, shipping "
        "notice, or return/refund for clothing, shoes, bags, jewelry, or fashion "
        "accessories. Marketing, newsletters, sale announcements, abandoned cart "
        "reminders, and wishlist emails are NOT orders: return is_clothing_order=false "
        "for those. Gift cards, beauty, home goods, and electronics are not clothing. "
        "For each clothing line item, give the product name in Title Case, the brand "
        "(often the retailer), color, size, and the price paid per unit. "
        "If a product image URL from the list clearly belongs to an item (the alt text "
        "or nearby text matches), copy that exact URL into image_url; otherwise leave it empty."
    )

    def extract_email(
        self, subject: str, sender: str, date: str, body: str, images: Sequence[dict]
    ) -> Optional[EmailExtraction]:
        image_lines = "\n".join(
            f"- {img['url']}  (alt: {img.get('alt') or 'none'})" for img in images
        ) or "(none)"
        text = (
            f"From: {sender}\nDate: {date}\nSubject: {subject}\n\n"
            f"Product image URLs found in the email:\n{image_lines}\n\n"
            f"Email body:\n{body}"
        )
        return self._parse(EmailExtraction, [{"type": "text", "text": text}], self.EMAIL_SYSTEM)

    # ---------------- Photos ----------------

    PHOTO_SYSTEM = (
        "You help someone build a catalog of the clothing they own from their personal "
        "photos. List each distinct clothing item, pair of shoes, bag, or visible "
        "accessory that the closet owner is wearing or holding. {owner_rule} "
        "Skip screenshots, memes, product photos from stores, and photos with no people "
        "unless clothing is laid out as if it belongs to the owner (for example a flat lay "
        "or mirror selfie). Give each item a specific, descriptive Title Case name (for "
        "example 'Olive Cropped Utility Jacket', not 'Jacket'), its color, pattern, and "
        "material if you can tell, and a brand only if a logo is clearly readable. "
        "For each item give a tight bounding box in absolute pixel coordinates of the "
        "image (x1,y1 top left; x2,y2 bottom right). The image is {w}x{h} pixels."
    )

    def extract_photo(
        self,
        jpeg_bytes: bytes,
        width: int,
        height: int,
        reference_photos: Sequence[bytes] = (),
        owner_box: Optional[Tuple[int, int, int, int]] = None,
    ) -> Optional[PhotoExtraction]:
        content: list = []
        if owner_box:
            x1, y1, x2, y2 = owner_box
            owner_rule = (
                f"Face matching found the closet owner's face at pixels ({x1},{y1}) to ({x2},{y2}). "
                "Only list items worn or held by the person with that face; ignore everyone else."
            )
        elif reference_photos:
            owner_rule = (
                "The first images are reference photos of the closet owner. Only list "
                "items worn by that person in the LAST image; ignore everyone else."
            )
            for ref in reference_photos:
                content.append(_image_block(ref))
            content.append({"type": "text", "text": "Above: reference photos of the owner. Below: photo to catalog."})
        else:
            owner_rule = (
                "Assume the owner is the main subject (the person taking a selfie, or the "
                "most prominent person). If it is a group photo with no clear main subject, "
                "set owner_visible=false and list nothing."
            )
        content.append(_image_block(jpeg_bytes))
        content.append({"type": "text", "text": "Catalog the owner's clothing in this photo."})
        system = self.PHOTO_SYSTEM.format(owner_rule=owner_rule, w=width, h=height)
        return self._parse(PhotoExtraction, content, system)

    # ---------------- Merging ----------------

    MERGE_SYSTEM = (
        "You are deduplicating a personal closet catalog. Each entry is a 'sighting' of "
        "a garment: either a line from an order email or an item seen in a photo. Group "
        "sightings that are the SAME physical item. Photo sightings of a very similar item "
        "(same type, color, and pattern) should usually be grouped together, and with an "
        "email purchase if the description matches. Different colors, sizes bought on "
        "purpose, or different styles are separate items. Two email lines for the same "
        "product in different orders are separate items unless one is a shipping notice "
        "for the other (same order number). A return line (returned=true) belongs in the same "
        "group as the purchase it refunds. Every input id must appear in exactly one "
        "group. For each group pick the best Title Case name, plus brand and color."
    )

    def merge(self, sightings: List[dict]) -> Optional[MergeResult]:
        text = "Sightings (JSON):\n" + json.dumps(sightings, indent=0)
        return self._parse(
            MergeResult,
            [{"type": "text", "text": text}],
            self.MERGE_SYSTEM,
            effort="medium",
        )


def _image_block(jpeg_bytes: bytes) -> dict:
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": "image/jpeg",
            "data": base64.standard_b64encode(jpeg_bytes).decode("ascii"),
        },
    }
