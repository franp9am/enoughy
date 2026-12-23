"""The link back at the top of the reading pages."""
import pytest


@pytest.mark.parametrize("page", ["/install", "/linux", "/manual", "/how", "/why"])
def test_the_link_back_leads_to_the_front_address_which_is_a_parents_dashboard(client, page):
    assert '<a class="back" href="https://testserver/">&larr; Enoughy</a>' in client.get(page).text
