"""The chat page's CSS and JS must be revalidated, or browsers show new HTML with old styles."""


def test_chat_assets_are_revalidated_on_every_load(client):
    for name in ("chat.css", "chat.js"):
        r = client.get(f"/chat-assets/{name}")
        assert r.status_code == 200
        assert r.headers["cache-control"] == "no-cache"
        assert r.headers.get("etag")  # so an unchanged file costs a 304, not a download


def test_unchanged_asset_answers_304(client):
    first = client.get("/chat-assets/chat.css")
    again = client.get("/chat-assets/chat.css", headers={"If-None-Match": first.headers["etag"]})
    assert again.status_code == 304


def _css(client) -> str:
    return client.get("/chat-assets/chat.css").text


def test_hidden_attribute_always_wins(client):
    # a rule like ".icon-btn { display:grid }" would otherwise show the widget-only close button
    assert "[hidden] { display:none !important; }" in _css(client)


def test_chat_page_is_light_only(client):
    css = _css(client)
    assert "prefers-color-scheme" not in css and "data-theme" not in css
    page = client.get("/chat").text
    assert 'content="light"' in page and "themeBtn" not in page
