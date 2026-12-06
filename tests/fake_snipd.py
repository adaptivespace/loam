"""A fake Snipd export API behind httpx.MockTransport (ADR 0036), as Snipd's own Obsidian plugin (v1.3.3) and a
third-party CLI that uses the same API read it; nothing here was seen live. The episodes and snips are invented.

- **The pairing** (`GET …/obsidian/auth?uuid=`): a long-poll that answers `{}` while you haven't signed in (`waits`
  polls), then `{"token": …}` once; a UUID it has handed the token for answers `{}` after.
- **The listing** (`GET …/obsidian/fetch-export-metadata[?updated_after=]`): the episodes with a snip changed after the
  mark (all without one), in batches of `batch`, each with `latest_snip_update_ts` and `total_snip_count`. Deleting a
  snip moves its episode's time, as an edit does (to check live).
- **The export** (`POST …/obsidian/export-episode-snips`): a ZIP of `metadata.json` and, for each episode asked for that
  has snips, `episodes/<id>_full_content.md`, rendered from the client's templates by putting each `{{variable}}`'s
  value in; a variable the plugin doesn't offer answers 400, as the CLI reports Snipd does.

Switches: `status` answers every call but the pairing's with it (401, 503); `limited` next calls answer 429 with
`retry_after`; `reshape` rewrites every exported file (another form); `left_out` episodes the export leaves out; `calls`
lists what was asked. The PullContract's protocol (tests/kit.py): `add`, `edit_note`, `drop`."""

import io
import json
import re
import uuid
import zipfile
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx

API = "https://api.snipd.com/v1/public/api/obsidian"
TOKEN = "snipd-SECRET-token-0123456789abcdefghijklmnop"
NOW = datetime(2026, 10, 20, 12, 0, tzinfo=UTC)
EPISODE_VARS = {"episode_title", "episode_image", "show_title", "show_author", "guests", "episode_publish_date", "episode_ai_description",
                "mentioned_books", "episode_duration", "episode_url", "show_url", "episode_export_date", "snips_section"}
SNIP_VARS = {"snip_title", "snip_url", "snip_tags", "snip_favorite_star", "snip_start_time", "snip_end_time", "snip_clipping_time",
             "snip_created_time", "snip_duration", "snip_note", "snip_quote", "snip_transcript", "snip_audio_player"}
VAR = re.compile(r"\{\{(\w+)\}\}")


def ids(n: int, prefix: str) -> str:
    """A UUID made from a number, so fixtures read alike each run."""
    return str(uuid.UUID(int=(int(prefix, 16) << 96) + n))


def clock(seconds: int) -> str:
    h, rest = divmod(seconds, 3600)
    return f"{h}:{rest // 60:02d}:{rest % 60:02d}" if h else f"{rest // 60}:{rest % 60:02d}"


class SnipdRemote:
    def __init__(self, batch: int = 2):
        self.at = NOW - timedelta(days=30)
        self.episodes: dict[str, dict] = {}
        self.batch = batch
        self.status: int | None = None
        self.limited = 0
        self.retry_after = "120"
        self.waits = 0  # polls answered without a token before the sign-in lands; None: it never does
        self.pairing_status: int | None = None  # the pairing answers this instead (400: refused)
        self.collected: set[str] = set()
        self.pairings: list[str] = []
        self.reshape = None
        self.left_out: set[str] = set()
        self.short = False  # the listing leaves out its last batch, still saying how many there are
        self.calls: list[tuple[str, str, dict]] = []
        self.token = TOKEN
        self.transport = httpx.MockTransport(self._handle)
        self.n = 0
        garden = self.episode("On Slow Gardens", "Field Notes Radio", "2026-09-01")
        self.snip(garden, 754, 812, "A garden is a conversation that lasts for years.", title="Gardens as conversation", note="Ask Ana about her plot.",
                  tags=("garden", "slow-living"), favorite=True)
        self.snip(garden, 95, 140, "Weeds are only plants out of place.", title="On weeds")
        self.snip(garden, 3725, 3790, "Leave one corner wild.", title="The wild corner", quote="> Leave one corner wild.\n> — Ana Novak")
        ferry = self.episode("The Patient Ferry", "The Long Walk", "2026-08-14")
        self.snip(ferry, 300, 345, "The ferry leaves when it is full, not when it is late.", title="Full, not late")
        self.snip(ferry, 610, 650, "Waiting is a skill you can practise.", title="Waiting")
        river = self.episode("Rivers Without Maps", "Field Notes Radio", "2026-07-02")
        self.snip(river, 42, 80, "A river always knows the way down.", title="The way down")

    # --- the account -------------------------------------------------------------------------------------------------

    def tick(self) -> str:
        self.at += timedelta(minutes=1)
        return self.at.isoformat().replace("+00:00", "Z")

    def episode(self, title: str, show: str, published: str) -> str:
        eid = ids(len(self.episodes) + 1, "e0")
        self.episodes[eid] = {"title": title, "show": show, "published": published, "snips": {}, "at": self.tick(),
                              "image": f"https://images.snipd.test/{eid}.jpg"}
        return eid

    def snip(self, eid: str, start: int, end: int, transcript: str, *, title: str = "", note: str = "", tags: tuple = (),
             favorite: bool = False, quote: str = "") -> str:
        self.n += 1
        sid = ids(self.n, "5a")
        self.episodes[eid]["snips"][sid] = {"start": start, "end": end, "transcript": transcript, "title": title, "note": note, "tags": tags,
                                            "favorite": favorite, "quote": quote, "created": self.tick()}
        self.episodes[eid]["at"] = self.at.isoformat().replace("+00:00", "Z")
        return sid

    def edit(self, eid: str, sid: str, **changes) -> None:
        self.episodes[eid]["snips"][sid].update(changes)
        self.episodes[eid]["at"] = self.tick()

    def delete(self, eid: str, sid: str) -> None:
        del self.episodes[eid]["snips"][sid]
        self.episodes[eid]["at"] = self.tick()

    def first(self, title: str) -> str:
        return next(eid for eid, e in self.episodes.items() if e["title"] == title)

    # --- the PullContract's protocol (tests/kit.py) ------------------------------------------------------------------

    def add(self) -> str:
        passage = "Every bridge was once a rope across a river."
        self.snip(self.first("Rivers Without Maps"), 900, 950, passage, title="Bridges")
        return passage

    def edit_note(self) -> str:
        eid = self.first("The Patient Ferry")
        sid = next(iter(self.episodes[eid]["snips"]))
        self.edit(eid, sid, note="Changed in Snipd.")
        return "Changed in Snipd."

    def drop(self) -> str:
        eid = self.first("The Patient Ferry")
        sid = list(self.episodes[eid]["snips"])[-1]
        passage = self.episodes[eid]["snips"][sid]["transcript"]
        self.delete(eid, sid)
        return passage

    # --- the API -------------------------------------------------------------------------------------------------------

    def _handle(self, request: httpx.Request) -> httpx.Response:
        url = urlsplit(str(request.url))
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        path = url.path.removeprefix("/v1/public/api/obsidian")
        body = json.loads(request.content) if request.content else {}
        self.calls.append((request.method, path, query | ({"episode_ids": body.get("episode_ids"), "keys": sorted(body)} if body else {})))
        assert url.scheme == "https" and url.hostname == "api.snipd.com", url
        if path == "/auth" and request.method == "GET":
            return self._pair(query.get("uuid", ""))
        if self.limited:
            self.limited -= 1
            return httpx.Response(429, headers={"Retry-After": self.retry_after})
        if self.status:
            return httpx.Response(self.status, json={"detail": "nope"})
        if request.headers.get("authorization") != f"Bearer {self.token}":
            return httpx.Response(401, json={"detail": "Unauthorized"})
        if path == "/fetch-export-metadata" and request.method == "GET":
            return httpx.Response(200, json=self.listing(query.get("updated_after")))
        if path == "/export-episode-snips" and request.method == "POST":
            return self._export(body)
        return httpx.Response(404)

    def _pair(self, pairing: str) -> httpx.Response:
        self.pairings.append(pairing)
        if self.pairing_status:
            return httpx.Response(self.pairing_status, json={"detail": "nope"})
        if pairing in self.collected or self.waits is None:
            return httpx.Response(200, json={})
        if self.waits:
            self.waits -= 1
            return httpx.Response(200, json={})
        self.collected.add(pairing)
        return httpx.Response(200, json={"token": self.token})

    def listing(self, after: str | None) -> dict:
        changed = [{"episode_id": eid, "latest_snip_update_ts": e["at"], "total_snip_count": len(e["snips"]), "updated_snip_count": len(e["snips"])}
                   for eid, e in self.episodes.items() if after is None or e["at"] > after]
        batches = [changed[i:i + self.batch] for i in range(0, len(changed), self.batch)]
        shown = batches[:-1] if self.short else batches
        return {"episode_batch_count": len(batches), "episode_batches": [{"index": i, "episodes": b} for i, b in enumerate(shown)]}

    def _export(self, body: dict) -> httpx.Response:
        episode_t, snip_t = body.get("episode_template", ""), body.get("snip_template", "")
        unknown = set(VAR.findall(episode_t)) - EPISODE_VARS | set(VAR.findall(snip_t)) - SNIP_VARS
        if unknown:
            return httpx.Response(400, json={"detail": f"Unknown template variables: {sorted(unknown)}"})
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
            meta = {"latest_snip_update_ts": max((e["at"] for e in self.episodes.values()), default=None), "episodes_data": {}, "shows_data": {}}
            for eid in body.get("episode_ids", []):
                e = self.episodes.get(eid)
                if e is None or not e["snips"] or eid in self.left_out:
                    continue
                snips = "".join(self._render(snip_t, self._snip_values(sid, s)) for sid, s in sorted(e["snips"].items(), key=lambda kv: kv[1]["created"]))
                text = self._render(episode_t, {"episode_title": e["title"], "show_title": e["show"], "episode_publish_date": e["published"],
                                                "episode_url": f"https://share.snipd.com/episode/{eid}", "episode_image": f"![]({e['image']})",
                                                "snips_section": snips})
                zf.writestr(f"episodes/{eid}_full_content.md", self.reshape(text) if self.reshape else text)
                meta["episodes_data"][eid] = {"episode_name": e["title"], "show_id": e["show"], "total_snip_count": len(e["snips"])}
            zf.writestr("metadata.json", json.dumps(meta))
        return httpx.Response(200, content=out.getvalue(), headers={"Content-Type": "application/zip"})

    @staticmethod
    def _snip_values(sid: str, s: dict) -> dict:
        return {"snip_url": f"https://share.snipd.com/snip/{sid}", "snip_title": s["title"], "snip_favorite_star": "⭐" if s["favorite"] else "",
                "snip_tags": " ".join(f"#{t}" for t in s["tags"]), "snip_start_time": clock(s["start"]), "snip_end_time": clock(s["end"]),
                "snip_created_time": s["created"], "snip_note": s["note"], "snip_quote": s["quote"], "snip_transcript": s["transcript"]}

    @staticmethod
    def _render(template: str, values: dict) -> str:
        return VAR.sub(lambda m: str(values.get(m.group(1), "")), template)
