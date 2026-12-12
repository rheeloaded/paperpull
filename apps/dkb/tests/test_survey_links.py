"""Diagnose only presses a checked document link on the DKB site."""

import sys
from pathlib import Path
from unittest import TestCase
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import dkb_site as site
from paperpull_core.controls import PRESS_JS


class TestSurveyLinks(TestCase):
    def survey(self, *, href=site.URLS["documents"], target=None, tag="a",
               in_form=False, form_attr=False, download=False, ping=False,
               actual_name="Dokumente", landed=None, start=site.URLS["home"],
               enclosing=None, unreadable=False, surveyed_name="Dokumente"):
        page = MagicMock()
        page.url = start
        link = MagicMock()
        anchor = {"href": href, "target": target, "download": download, "ping": ping}
        link.evaluate.return_value = {
            "tag": tag, "type": None, "inForm": in_form, "formAttr": form_attr,
            "own": anchor if tag == "a" else None,
            "outer": anchor if tag == "a" else None,
            "enclosing": enclosing,
        }
        if unreadable:
            link.evaluate.side_effect = RuntimeError

        def find_link(role, *, name):
            self.assertEqual(role, "link")
            locator = MagicMock()
            if name.fullmatch(actual_name):
                locator.first.element_handle.return_value = link
            else:
                locator.first.element_handle.side_effect = TimeoutError
            return locator

        page.get_by_role.side_effect = find_link

        def click(timeout):
            page.url = landed or href

        link.click.side_effect = click
        summary = {"controls": [{"role": "link", "text": surveyed_name, "survey": True}]}
        with patch.object(site, "_page_summary", side_effect=[summary, {}]):
            report = site.survey(page, dwell_ms=0)
        return report, link, page

    def assert_skipped(self, **candidate):
        report, link, page = self.survey(**candidate)
        link.click.assert_not_called()
        page.go_back.assert_not_called()
        self.assertEqual(report["links_skipped"], 1)
        self.assertEqual(len(report["pages"]), 1)

    def test_a_documents_link_to_another_host_is_skipped(self):
        self.assert_skipped(href="https://example.invalid/documents")

    def test_a_javascript_link_is_skipped(self):
        self.assert_skipped(href="javascript:void(0)")

    def test_an_http_link_is_skipped(self):
        self.assert_skipped(href="http://banking.dkb.de/postbox")

    def test_a_link_inside_a_form_is_skipped(self):
        self.assert_skipped(in_form=True)

    def test_a_link_associated_with_a_form_is_skipped(self):
        self.assert_skipped(form_attr=True)

    def test_a_link_role_on_a_different_tag_is_skipped(self):
        self.assert_skipped(tag="span")

    def test_a_link_inside_a_button_is_skipped(self):
        self.assert_skipped(enclosing={"tag": "button", "type": "button"})

    def test_an_unreadable_link_is_skipped(self):
        self.assert_skipped(unreadable=True)

    def test_an_anchor_without_an_href_is_skipped(self):
        self.assert_skipped(href=None)

    def test_a_link_opening_a_new_tab_is_skipped(self):
        self.assert_skipped(target="_BLANK")

    def test_a_link_that_downloads_is_skipped(self):
        self.assert_skipped(download=True)

    def test_a_link_with_a_ping_is_skipped(self):
        self.assert_skipped(ping=True)

    def test_a_link_whose_accessible_name_differs_is_skipped(self):
        self.assert_skipped(actual_name="Dokumente verwalten")

    def test_a_link_refused_by_the_label_guard_is_counted(self):
        self.assert_skipped(surveyed_name="Mailbox", actual_name="Mailbox")

    def test_links_to_account_actions_are_skipped(self):
        for route in ("/log-out", "/login", "/profile/%73ettings", "/userSettings",
                      "/#/einstellungen", "?action=submit"):
            with self.subTest(route=route):
                self.assert_skipped(href=site.BASE + route)

    def test_a_link_on_a_page_outside_dkb_is_skipped(self):
        self.assert_skipped(start="https://example.invalid/")

    def test_a_plain_documents_link_is_pressed_and_surveyed(self):
        report, link, page = self.survey()
        link.evaluate.assert_called_once_with(PRESS_JS)
        link.click.assert_called_once_with(timeout=5000)
        page.go_back.assert_called_once()
        self.assertEqual(report["links_skipped"], 0)
        self.assertEqual(report["pages"][1]["followed_from"], "Dokumente")

    def test_a_link_that_redirects_off_site_is_left_after_the_press(self):
        report, link, page = self.survey(landed="https://example.invalid/")
        link.click.assert_called_once_with(timeout=5000)
        page.go_back.assert_called_once_with()
        self.assertEqual(len(report["pages"]), 1)
