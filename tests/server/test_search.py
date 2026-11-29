"""Search engines are told which pages to index and where to find them."""


def test_robots_points_to_the_sitemap_and_skips_the_api(client):
    answer = client.get("/robots.txt")
    assert answer.status_code == 200
    assert answer.headers["content-type"].startswith("text/plain")
    assert "Sitemap: https://enoughy.com/sitemap.xml" in answer.text
    assert "Disallow: /api/" in answer.text


def test_sitemap_lists_the_front_page_at_its_bare_address(client):
    answer = client.get("/sitemap.xml")
    assert answer.status_code == 200
    assert answer.headers["content-type"] == "application/xml"
    assert "<loc>https://enoughy.com/</loc>" in answer.text
    assert "<loc>https://enoughy.com/cs</loc>" in answer.text
    assert "/intro" not in answer.text


HREFLANGS = [
    '<link rel="alternate" hreflang="en" href="https://enoughy.com/">',
    '<link rel="alternate" hreflang="cs" href="https://enoughy.com/cs">',
    '<link rel="alternate" hreflang="x-default" href="https://enoughy.com/">',
]


def test_the_czech_front_page_is_czech_and_its_own_address(client):
    answer = client.get("/cs")
    assert answer.status_code == 200
    assert '<html lang="cs">' in answer.text
    assert "Časový limit na PC vašeho dítěte." in answer.text
    assert 'href="https://testserver/install">enoughy.com/install' in answer.text  # the setup steps
    assert 'href="https://testserver/register">Registrovat' in answer.text
    assert '<link rel="canonical" href="https://enoughy.com/cs">' in answer.text
    for link in HREFLANGS:
        assert link in answer.text


def test_the_english_front_page_names_its_czech_twin(client):
    answer = client.get("/")
    assert '<html lang="en">' in answer.text
    assert '<link rel="canonical" href="https://enoughy.com/">' in answer.text
    for link in HREFLANGS:
        assert link in answer.text


def test_seznam_finds_its_verification_on_both_front_pages(client):
    for page in ("/", "/cs"):
        assert '<meta name="seznam-wmt" content="x4923qLC1POfb4ICHV8jREj3U56fG9aG">' in client.get(page).text


def test_a_shared_front_page_has_a_picture_and_its_own_words(client):
    for page, address, title in (
        ("/", "https://enoughy.com/", "Enoughy: a daily screen-time limit for a child's Windows PC"),
        ("/cs", "https://enoughy.com/cs", "Enoughy: denní časový limit na dětském počítači s Windows"),
    ):
        text = client.get(page).text
        assert f'<meta property="og:title" content="{title}">' in text
        assert f'<meta property="og:url" content="{address}">' in text
        assert '<meta property="og:image" content="https://enoughy.com/static/hero.jpg">' in text
    assert '<meta property="og:description" content="Denní časový limit, ' in client.get("/cs").text


def test_the_forms_and_the_code_page_are_kept_out_of_the_index(client):
    noindex = '<meta name="robots" content="noindex">'
    for page in ("/login", "/register", "/extra-time-codes"):
        assert noindex in client.get(page).text
    assert "<title>Parent login &middot; Enoughy</title>" in client.get("/login").text
    assert "<title>Parent registration &middot; Enoughy</title>" in client.get("/register").text
    for page in ("/", "/cs", "/how", "/why", "/manual"):
        assert noindex not in client.get(page).text


def test_the_public_pages_answer_head_and_logout_does_not(client):
    for page in ("/", "/intro", "/cs", "/how", "/why", "/manual", "/health"):
        assert client.head(page).status_code == 200
    assert client.head("/install", follow_redirects=False).status_code == 302
    assert client.head("/logout", follow_redirects=False).status_code == 405
