"""Move saved edits along when the layout files change.

Texts and images are stored by position. When a layout gains or loses a
sentence, every later position shifts. Each row therefore remembers the text it
was made from, and this module finds the new place of that text. An editor's
own wording always follows its sentence; everything untouched takes the text of
the new layout. Edits whose sentence is gone are reported, never misplaced.
"""
import json
from copy import deepcopy
from difflib import SequenceMatcher
from pathlib import Path

from wagtail.models import Page, Revision

from .blocks import blocks_for
from .models import LegacyBlock, LegacyImage, LegacyText
from .rendering import editable_images, editable_nodes, source_document

# Layouts of 13 October 2026, for rows saved before they remembered their text.
BASELINE = json.loads((Path(__file__).parent / "baseline" / "2026-10-13.json").read_text(encoding="utf-8"))
KINDS = {"h1": "Pääotsikko", "h2": "Väliotsikko", "h3": "Otsikko", "h4": "Otsikko", "p": "Kappale", "a": "Linkin teksti", "li": "Luettelo"}
CLOSE_ENOUGH = 0.6


def layout_title(source_file, soup):
    return "Etusivu" if source_file == "index.html" else soup.title.get_text().split("·")[0].strip()


def layout_description(soup):
    meta = soup.find("meta", attrs={"name": "description"})
    return meta.get("content", "") if meta else ""


def layout_texts(soup, shared_values):
    rows = []
    for key, node in enumerate(editable_nodes(soup)):
        text = str(node).strip()
        if text in shared_values:
            continue
        closest = node.find_parent(list(KINDS))
        label = KINDS.get(closest.name if closest else "", "Teksti") + " · " + text[:150]
        rows.append({"key": key, "label": label, "original": text, "value": text, "sort_order": key})
    return rows


def layout_images(soup, portraits):
    rows = []
    for key, image in enumerate(editable_images(soup)):
        source = image["src"]
        # Personal portraits are edited once from the shared expert record.
        if source.startswith(portraits):
            continue
        alt = image.get("alt", "")
        rows.append({"key": key, "label": Path(source).name, "source": source, "alt_text": alt, "original_alt": alt, "image": None, "sort_order": key})
    return rows


def _text_origin(row, baseline):
    if row.get("original"):
        return row["original"]
    start = row["label"].partition(" · ")[2]
    texts = baseline.get("texts", [])
    if row["key"] < len(texts) and texts[row["key"]].startswith(start):
        return texts[row["key"]]
    return next((text for text in texts if start and text.startswith(start)), start)


def _pair(old, new):
    """Pair rows of the old and the new layout, keeping their order."""
    pairs, used = {}, set()
    matcher = SequenceMatcher(None, old, new, autojunk=False)
    gaps = []
    for action, a, b, c, d in matcher.get_opcodes():
        if action == "equal":
            for index in range(b - a):
                pairs[a + index] = c + index
                used.add(c + index)
        else:
            gaps.append((range(a, b), range(c, d)))
    # A sentence that moved elsewhere on the page.
    for index, text in enumerate(old):
        if index not in pairs:
            place = next((n for n, candidate in enumerate(new) if n not in used and candidate == text), None)
            if place is not None:
                pairs[index] = place
                used.add(place)
    # A sentence that was only reworded in the layout, in the same spot.
    for before, after in gaps:
        for index in before:
            if index in pairs:
                continue
            scored = [(SequenceMatcher(None, old[index], new[n], autojunk=False).ratio(), n) for n in after if n not in used]
            if scored and max(scored)[0] >= CLOSE_ENOUGH:
                pairs[index] = max(scored)[1]
                used.add(max(scored)[1])
    return pairs


def move_texts(rows, wanted, baseline):
    rows = sorted(rows, key=lambda row: row["key"])
    origins = [_text_origin(row, baseline) for row in rows]
    result, lost = [dict(row) for row in wanted], []
    pairs = _pair(origins, [row["original"] for row in wanted])
    for index, row in enumerate(rows):
        edited = row["value"].strip() != origins[index].strip()
        place = pairs.get(index)
        if place is None:
            if edited:
                lost.append((origins[index], row["value"]))
            continue
        result[place]["pk"] = row.get("pk")
        if edited:
            result[place]["value"] = row["value"]
    return result, lost


def move_images(rows, wanted, baseline):
    rows = sorted(rows, key=lambda row: row["key"])
    known = baseline.get("images", [])
    origins = []
    for row in rows:
        source, alt = row.get("source"), row.get("original_alt", "")
        if not source:
            source, alt = next(([s, a] for i, (s, a) in enumerate(known) if i == row["key"] and Path(s).name == row["label"]), ["assets/" + row["label"], row["alt_text"]])
        origins.append((source, alt))
    result, lost = [dict(row) for row in wanted], []
    pairs = _pair([source for source, _alt in origins], [row["source"] for row in wanted])
    for index, row in enumerate(rows):
        place = pairs.get(index)
        edited_alt = row["alt_text"] != origins[index][1]
        if place is None:
            if edited_alt or row.get("image"):
                lost.append((origins[index][0], row["alt_text"]))
            continue
        result[place]["pk"] = row.get("pk")
        result[place]["image"] = row.get("image")
        if edited_alt:
            result[place]["alt_text"] = row["alt_text"]
    return result, lost


def move_blocks(rows, wanted):
    saved = {row["key"]: row for row in rows}
    return [row | {"pk": saved[row["key"]].get("pk"), "visible": saved[row["key"]]["visible"]} if row["key"] in saved else dict(row) for row in wanted]


TEXT_FIELDS = ("key", "label", "original", "value", "sort_order")
IMAGE_FIELDS = ("key", "label", "source", "alt_text", "original_alt", "sort_order")
BLOCK_FIELDS = ("key", "label", "visible", "sort_order")


def _store(model, page, rows, fields, relation=None):
    """Write live rows. Matched rows keep their identity for the editor form."""
    existing = {row.pk: row for row in model.objects.filter(page_id=page.pk)}
    kept = {}
    for row in rows:
        item = existing.pop(row.get("pk"), None) or model(page_id=page.pk)
        values = {field: row[field] for field in fields}
        if relation:
            values[relation + "_id"] = row.get(relation)
        if item.pk is None or any(getattr(item, name) != value for name, value in values.items()):
            for name, value in values.items():
                setattr(item, name, value)
            item.save()
        kept[row["key"]] = item.pk
    if existing:
        model.objects.filter(pk__in=existing).delete()
    return kept


def sync_page(page, shared_values, portraits):
    """Bring one page, its live version and its draft, to the current layout."""
    soup = source_document(page.source_file)
    baseline = BASELINE.get(page.source_file, {})
    texts, images = layout_texts(soup, shared_values), layout_images(soup, portraits)
    blocks = [{"key": key, "label": label, "visible": visible, "sort_order": order} for order, (key, _css, label, visible) in enumerate(blocks_for(page.source_file))]
    lost = []

    def moved(content):
        new_texts, lost_texts = move_texts(content["texts"], texts, baseline)
        new_images, lost_images = move_images(content["images"], images, baseline)
        lost.extend(item for item in lost_texts + lost_images if item not in lost)
        return new_texts, new_images, move_blocks(content["blocks"], blocks)

    live = {
        "texts": list(LegacyText.objects.filter(page_id=page.pk).values("pk", *TEXT_FIELDS)),
        "images": list(LegacyImage.objects.filter(page_id=page.pk).values("pk", "image", *IMAGE_FIELDS)),
        "blocks": list(LegacyBlock.objects.filter(page_id=page.pk).values("pk", *BLOCK_FIELDS)),
    }
    new_texts, new_images, new_blocks = moved(live)
    ids = {
        "texts": _store(LegacyText, page, new_texts, TEXT_FIELDS),
        "images": _store(LegacyImage, page, new_images, IMAGE_FIELDS, "image"),
        "blocks": _store(LegacyBlock, page, new_blocks, BLOCK_FIELDS),
    }

    # The admin title and search description follow the layout until edited.
    renamed = {}
    for field, old, new in (("title", baseline.get("title"), layout_title(page.source_file, soup)), ("search_description", baseline.get("description"), layout_description(soup))):
        if old and old != new:
            renamed[field] = (old, new)
    for field, (old, new) in renamed.items():
        Page.objects.filter(pk=page.pk, **{field: old}).update(**{field: new})
        if field == "title":
            Page.objects.filter(pk=page.pk, draft_title=old).update(draft_title=new)

    current = Revision.page_revisions.filter(object_id=str(page.pk)).filter(pk__in={page.live_revision_id, page.latest_revision_id} - {None})
    scheduled = Revision.page_revisions.filter(object_id=str(page.pk), approved_go_live_at__isnull=False)
    for revision in (current | scheduled).distinct():
        content = deepcopy(revision.content)
        rows = dict(zip(("texts", "images", "blocks"), moved({name: content.get(name, []) for name in ("texts", "images", "blocks")})))
        for name, fields in (("texts", TEXT_FIELDS), ("images", IMAGE_FIELDS), ("blocks", BLOCK_FIELDS)):
            content[name] = [{"pk": ids[name][row["key"]], "page": page.pk, **{field: row[field] for field in fields}, **({"image": row.get("image")} if name == "images" else {})} for row in rows[name]]
        for field, (old, new) in renamed.items():
            if content.get(field) == old:
                content[field] = new
        if content != revision.content:
            Revision.objects.filter(pk=revision.pk).update(content=content)
    return lost
