"""Event-to-site linking rules, mutations, and list reads."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.event import Event
from app.models.media import Media
from app.models.site import EventSiteLink, LinkEffect, Site
from app.models.user import User
from app.schemas.site import EventSiteLinkRead, SiteEventLinkCreate
from app.services.event_filters import site_linkable_events
from app.services.row_locks import lock_live_event, lock_row

from .errors import EventNotLinkableError, NotEventOwnerError, SiteNotFoundError
from .reads import site_images, site_item, visible_sites


def _require_event_owner(event: Event, user: User) -> None:
    if event.owner_id != user.id:
        raise NotEventOwnerError("Only the event's owner links it to a site")


def _require_linkable(db: Session, event_ids: Sequence[uuid.UUID]) -> None:
    linkable = set(
        db.scalars(select(Event.id).where(Event.id.in_(event_ids), site_linkable_events()))
    )
    if any(event_id not in linkable for event_id in event_ids):
        raise EventNotLinkableError("Only a published, visible event can be linked to a site")


def lock_own_events(db: Session, *, user: User, links: Sequence[SiteEventLinkCreate]) -> None:
    """Lock every event of ``links`` in id order, then check ownership and linkability.
    Refusals in order: not the event's owner (403), not linkable (409)."""
    event_ids = sorted(link.event_id for link in links)
    if not event_ids:
        return
    locked = {
        row.id: row for row in lock_row(db, Event, Event.id.in_(event_ids)).order_by(Event.id).all()
    }
    for event_id in event_ids:
        row = locked.get(event_id)
        if row is not None and row.owner_id != user.id:
            raise NotEventOwnerError("Only the event's owner links it to a site")
    _require_linkable(db, event_ids)


def own_links(db: Session, *, site_id: uuid.UUID, user: User) -> dict[uuid.UUID, EventSiteLink]:
    """The links of ``site_id`` to the caller's events that the site shows, by event."""
    rows = (
        db.query(EventSiteLink)
        .join(Event, Event.id == EventSiteLink.event_id)
        .filter(EventSiteLink.site_id == site_id, Event.owner_id == user.id, site_linkable_events())
        .all()
    )
    return {row.event_id: row for row in rows}


def set_links(
    db: Session,
    *,
    site_id: uuid.UUID,
    current: dict[uuid.UUID, EventSiteLink],
    links: Sequence[SiteEventLinkCreate],
) -> None:
    """Make ``links`` the caller's links to the site, deleting omitted current links."""
    wanted = {link.event_id: link.effect for link in links}
    for event_id, row in current.items():
        if event_id not in wanted:
            db.delete(row)
        elif row.effect != wanted[event_id]:
            row.effect = wanted[event_id]
    for event_id, effect in wanted.items():
        if event_id not in current:
            db.add(EventSiteLink(event_id=event_id, site_id=site_id, effect=effect))


def links_change(
    current: dict[uuid.UUID, EventSiteLink], links: Sequence[SiteEventLinkCreate]
) -> bool:
    return {event_id: row.effect for event_id, row in current.items()} != {
        link.event_id: link.effect for link in links
    }


def _link_read(
    site: Site, link: EventSiteLink, images: dict[uuid.UUID, Media]
) -> EventSiteLinkRead:
    return EventSiteLinkRead(
        site=site_item(site, images),
        effect=link.effect,
        linked_at=link.linked_at,
    )


def list_event_links(db: Session, *, event_id: uuid.UUID) -> list[EventSiteLinkRead]:
    """The visible sites an event is linked to now, oldest link first."""
    rows = (
        db.query(Site, EventSiteLink)
        .join(EventSiteLink, EventSiteLink.site_id == Site.id)
        .filter(EventSiteLink.event_id == event_id, *visible_sites())
        .order_by(EventSiteLink.linked_at, Site.id)
        .all()
    )
    images = site_images(db, [site.id for site, _ in rows])
    return [_link_read(site, link, images) for site, link in rows]


def _link(db: Session, *, event_id: uuid.UUID, site_id: uuid.UUID) -> EventSiteLink | None:
    return (
        db.query(EventSiteLink)
        .filter(EventSiteLink.event_id == event_id, EventSiteLink.site_id == site_id)
        .first()
    )


def link_event(
    db: Session, *, event_id: uuid.UUID, user: User, site_id: uuid.UUID, effect: LinkEffect
) -> EventSiteLinkRead:
    """Link the caller's event to a site, or update its link effect. Files no version.

    Locks Site before Event (matching ``publish_version``) so concurrent writes serialize
    without deadlock.
    """
    site = lock_row(db, Site, Site.id == site_id, *visible_sites()).first()
    locked_event = lock_live_event(db, event_id)
    _require_event_owner(locked_event, user)
    _require_linkable(db, [locked_event.id])
    if site is None:
        raise SiteNotFoundError("Site not found")
    link = _link(db, event_id=locked_event.id, site_id=site.id)
    if link is None:
        link = EventSiteLink(event_id=locked_event.id, site_id=site.id, effect=effect)
        db.add(link)
    else:
        link.effect = effect
    db.commit()
    reloaded_site, reloaded_link = (
        db.query(Site, EventSiteLink)
        .join(EventSiteLink, EventSiteLink.site_id == Site.id)
        .filter(EventSiteLink.event_id == event_id, EventSiteLink.site_id == site_id)
        .one()
    )
    return _link_read(reloaded_site, reloaded_link, site_images(db, [site_id]))


def unlink_event(db: Session, *, event_id: uuid.UUID, user: User, site_id: uuid.UUID) -> None:
    """Idempotent; files no version."""
    locked_event = lock_live_event(db, event_id)
    _require_event_owner(locked_event, user)
    db.query(EventSiteLink).filter(
        EventSiteLink.event_id == locked_event.id, EventSiteLink.site_id == site_id
    ).delete(synchronize_session=False)
    db.commit()
