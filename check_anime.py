import html
import json
import os
import re
import time
import requests

ANILIST_URL = "https://graphql.anilist.co"
STATE_FILE = "seen_releasing.json"
NTFY_TOPIC = os.environ["NTFY_TOPIC"]

QUERY = """
query ($page: Int) {
  Page(page: $page, perPage: 50) {
    pageInfo {
      hasNextPage
    }
    media(type: ANIME, status: RELEASING) {
      id
      title {
        romaji
        english
      }
      episodes
      genres
      tags {
        name
        isMediaSpoiler
        isAdult
      }
      description(asHtml: false)
    }
  }
}
"""

BY_ID_QUERY = """
query ($ids: [Int]) {
  Page(perPage: 50) {
    media(id_in: $ids, type: ANIME) {
      id
      title {
        romaji
        english
      }
      status
      episodes
      genres
      tags {
        name
        isMediaSpoiler
        isAdult
      }
      description(asHtml: false)
    }
  }
}
"""


def clean_text(text: str | None, max_len: int = 450) -> str:
    if not text:
        return "No description available."
    plain = html.unescape(re.sub(r"<[^>]+>", "", text)).strip()
    plain = re.sub(r"\s+", " ", plain)
    if len(plain) > max_len:
        return plain[: max_len - 3].rstrip() + "..."
    return plain


def format_tags(tags: list[dict] | None, limit: int = 8) -> str:
    if not tags:
        return "None"
    safe_names = [
        t["name"]
        for t in tags
        if not t.get("isMediaSpoiler") and not t.get("isAdult") and t.get("name")
    ]
    if not safe_names:
        return "None"
    shown = safe_names[:limit]
    extra = len(safe_names) - len(shown)
    return ", ".join(shown) + (f" (+{extra} more)" if extra > 0 else "")


def load_state() -> dict:
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_state(state: dict) -> None:
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, sort_keys=True)


def post_graphql(query: str, variables: dict) -> dict:
    resp = requests.post(
        ANILIST_URL,
        json={"query": query, "variables": variables},
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        timeout=25,
    )
    resp.raise_for_status()
    payload = resp.json()
    if payload.get("errors"):
        raise RuntimeError(f"AniList GraphQL error: {payload['errors']}")
    return payload["data"]


def fetch_all_releasing() -> dict[str, dict]:
    releasing = {}
    page = 1
    while True:
        data = post_graphql(QUERY, {"page": page})
        page_data = data["Page"]
        for item in page_data["media"]:
            releasing[str(item["id"])] = item
        if not page_data["pageInfo"]["hasNextPage"]:
            break
        page += 1
        time.sleep(1.0)
    return releasing


def fetch_by_ids(ids: list[int]) -> dict[str, dict]:
    results = {}
    for i in range(0, len(ids), 50):
        chunk = ids[i : i + 50]
        data = post_graphql(BY_ID_QUERY, {"ids": chunk})
        for item in data["Page"]["media"]:
            results[str(item["id"])] = item
        time.sleep(1.0)
    return results


def send_notification(anime: dict) -> None:
    title = anime["title"]["english"] or anime["title"]["romaji"] or f"Anime #{anime['id']}"
    episodes = anime.get("episodes")
    ep_line = f"**Episodes:** {episodes}\n" if episodes else ""
    genres = ", ".join(anime.get("genres") or []) or "None"
    tags = format_tags(anime.get("tags"))
    desc = clean_text(anime.get("description"))

    body = (
        f"{ep_line}"
        f"**Genres:** {genres}\n"
        f"**Tags:** {tags}\n\n"
        f"**Description:** {desc}"
    )

    safe_title = f"Finished: {title}".encode("ascii", "ignore").decode("ascii") or "Anime Finished"

    resp = requests.post(
        f"https://ntfy.sh/{NTFY_TOPIC}",
        data=body.encode("utf-8"),
        headers={
            "Title": safe_title[:100],
            "Markdown": "yes",
        },
        timeout=20,
    )
    resp.raise_for_status()


def main() -> None:
    state = load_state()
    currently_releasing = fetch_all_releasing()

    missing_ids = [int(aid) for aid in state.keys() if aid not in currently_releasing]
    updated_missing = fetch_by_ids(missing_ids) if missing_ids else {}

    notified_any = False
    for aid in list(state.keys()):
        if aid not in currently_releasing:
            anime = updated_missing.get(aid)
            if anime and anime.get("status") == "FINISHED":
                send_notification(anime)
                notified_any = True
            del state[aid]

    for aid, anime in currently_releasing.items():
        if aid not in state:
            state[aid] = {
                "title": anime["title"]["english"] or anime["title"]["romaji"]
            }

    save_state(state)
    print(f"Tracked releasing count: {len(state)} | Sent finish alerts: {notified_any}")


if __name__ == "__main__":
    main()
