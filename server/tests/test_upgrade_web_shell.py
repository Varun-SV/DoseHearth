from fastapi.staticfiles import StaticFiles

from dosehearth.api import app


def test_native_html_revalidates_without_changing_asset_or_api_behavior(client, tmp_path):
    (tmp_path / "index.html").write_text("<title>DoseHearth</title>")
    (tmp_path / "app.js").write_text("console.log('loaded')")
    routes = list(app.router.routes)
    app.mount("/upgrade-probe", StaticFiles(directory=tmp_path, html=True))
    try:
        shell = client.get("/upgrade-probe/")
        assert shell.status_code == 200
        assert shell.headers["cache-control"] == "no-cache"
        assert client.get("/upgrade-probe/app.js").status_code == 200
        assert client.get("/upgrade-probe/removed-old-bundle.js").status_code == 404
        assert client.get("/api/v1/setup/status").headers["cache-control"] == "no-store"
    finally:
        app.router.routes[:] = routes
