"""Server-side search pages (Equipment, Suppliers, Finished jobs) search as you
type: app/static/js/live-search.js re-fetches the same URL and swaps the
regions marked data-live-region. These tests pin the contract that script
relies on -- the form is opted in, and every region it swaps exists in the
page *and* changes with the query -- since the JS itself can't run here."""
import re

from app.db import get_db

from .conftest import login


def _regions(html):
    return set(re.findall(r'data-live-region="([^"]+)"', html))


def _seed(app):
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO equipment (unit_number, equipment_type, make, model) VALUES ('001', 'Truck', 'Ford', 'F-650')")
        db.execute("INSERT INTO equipment (unit_number, equipment_type, make, model) VALUES ('002', 'Truck', 'RAM', '1500')")
        db.execute("INSERT INTO suppliers (name) VALUES ('Acme Parts')")
        db.execute("INSERT INTO suppliers (name) VALUES ('Zed Tires')")
        db.commit()


def test_equipment_search_form_and_regions(app, client):
    _seed(app)
    login(client, "viewer")
    page = client.get("/equipment/").get_data(as_text=True)
    assert "data-live-search" in page and "js/live-search.js" in page
    assert _regions(page) == {"header", "clear", "results"}

    found = client.get("/equipment/?q=RAM").get_data(as_text=True)
    assert _regions(found) == {"header", "clear", "results"}      # same regions in the reply
    assert "1 item" in found and "RAM" in found and "F-650" not in found
    assert "q=RAM" in found                                       # header's Export CSV link follows the search
    assert 'class="btn">Clear</a>' in found                       # Clear appears once there's a query


def test_supplier_search_regions(app, client):
    _seed(app)
    login(client, "viewer")
    page = client.get("/suppliers/").get_data(as_text=True)
    assert "data-live-search" in page and "js/live-search.js" in page
    assert _regions(page) == {"header", "clear", "results"}

    found = client.get("/suppliers/?q=acme").get_data(as_text=True)
    assert "Acme Parts" in found and "Zed Tires" not in found and "1 supplier" in found


def test_finished_jobs_search_regions(app, client):
    login(client, "viewer")
    page = client.get("/whiteboard/finished").get_data(as_text=True)
    assert "data-live-search" in page and "js/live-search.js" in page
    assert _regions(page) == {"results"}
    assert "newest first" in page

    found = client.get("/whiteboard/finished?q=nothing-matches-this").get_data(as_text=True)
    assert _regions(found) == {"results"}
    assert 'No finished jobs match "nothing-matches-this"' in found and "newest first" not in found
