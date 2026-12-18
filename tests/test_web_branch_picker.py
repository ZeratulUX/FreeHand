"""The composer's complete branch list is searchable without sending a message or changing worktree semantics."""
from __future__ import annotations

import json

import pytest

from browser_ui import click, key, review_screenshots
from test_gitflow import many_branches, repo
import test_web_e2e as e2e
import test_workbench as wb
from test_web_workbench import start

client = wb.client
chrome_page = e2e.chrome_page
CHIP = "#composer .chip.branch"
SEARCH = ".branches-menu input[type=search]"


def search(page, text):
    click(page, SEARCH)
    page.eval(f"document.querySelector({json.dumps(SEARCH)}).select()")
    page.call("Input.insertText", {"text": text})


def open_picker(page):
    click(page, CHIP)
    page.wait_for("Boolean(document.querySelector('.pop'))")


def in_view(page):
    return page.eval("(() => { const r = document.querySelector('.pop').getBoundingClientRect(); "
                     "return r.left >= 8 && r.top >= 8 && r.right <= innerWidth - 8 "
                     "&& r.bottom <= innerHeight - 8; })()")


@pytest.mark.parametrize("existing", [False, True], ids=["new-worktree", "switch"])
def test_all_branches_can_be_searched_and_main_selected(client, chrome_page, existing):
    cwd, page = client.hub.cwd, chrome_page
    branches = many_branches(cwd)
    sid = wb.create(client)
    start(page, client, sid)
    if not existing:
        page.eval(f"openFolder({json.dumps(str(cwd))})")
        page.wait_for("!view.session && Boolean(view.cwd)")
    page.eval("freehandPanels.refresh({pr:false})")
    click(page, "#input")
    page.call("Input.insertText", {"text": "Keep this draft"})
    open_picker(page)
    assert page.eval("[...document.querySelectorAll('.branch-list button')].map(b => b.title)") == branches[1:]
    assert page.eval("document.activeElement.matches('.branches-menu input')")
    assert in_view(page)
    assert page.eval("(() => { const l = document.querySelector('.branch-list'); "
                     "return l.scrollHeight > l.clientHeight; })()")
    review_screenshots(page, "branches-switch" if existing else "branches-worktree")
    key(page, "ArrowUp")
    assert page.eval("document.activeElement.title") == "main"
    key(page, "Home")
    assert page.eval("document.activeElement.title") == "feature/001"
    key(page, "End")
    assert page.eval("document.activeElement.title") == "main"
    search(page, "URE/20")
    assert page.eval("[...document.querySelectorAll('.branch-list button')].map(b => b.title)") == branches[200:205]
    search(page, "")
    assert page.eval("document.querySelectorAll('.branch-list button').length") == 205
    search(page, "no-such-branch")
    assert page.eval("document.querySelector('.branch-list').textContent") == "No branches match"
    key(page, "Enter")
    assert page.eval("Boolean(document.querySelector('.branches-menu')) && !dialog.open")
    assert wb.git(cwd, "branch", "--show-current").strip() == "feature/000"
    search(page, " MAiN ")
    assert page.eval("[...document.querySelectorAll('.branch-list button')].map(b => b.title)") == ["main"]
    assert in_view(page)
    # Confirming an IME candidate must not switch branches or open the worktree dialog.
    page.eval("document.activeElement.dispatchEvent(new KeyboardEvent('keydown', "
              "{key:'Enter', keyCode:229, bubbles:true}))")
    assert page.eval("Boolean(document.querySelector('.branches-menu')) && !dialog.open")
    if existing:
        click(page, ".branch-list button")
    else:
        key(page, "Enter")
    if existing:
        page.wait_for("document.querySelector('#composer .chip.branch').textContent === 'main'")
        assert wb.git(cwd, "branch", "--show-current").strip() == "main"
    else:
        page.wait_for("dialog.open")
        assert "from main" in page.eval("dialog.textContent")
        page.eval("dialog.querySelector('input').select()")
        page.call("Input.insertText", {"text": "freehand/from-main"})
        key(page, "Enter")
        page.wait_for("view.nextWorktree?.base === 'main' && !dialog.open")
        assert page.eval("freehandNewSession()") == {"worktree": {"branch": "freehand/from-main", "base": "main"}}
        assert page.eval(f"document.querySelector({json.dumps(CHIP)}).getAttribute('aria-label')") == (
            "Branch: New worktree · freehand/from-main"
        )
        assert wb.git(cwd, "branch", "--show-current").strip() == "feature/000"
        open_picker(page)
        click(page, ".branch-before button")  # The Local action remains available after choosing a worktree.
        assert page.eval("freehandNewSession()") == {}
    assert page.eval("input.value") == "Keep this draft"
    assert client.hub.controller(sid).agent.meta["model_calls"] == 0
    assert not page.exceptions


def test_branch_picker_dismissal_search_reset_and_small_viewports(client, chrome_page):
    page = chrome_page
    many_branches(client.hub.cwd)
    start(page, client, wb.create(client))
    page.eval("freehandPanels.refresh({pr:false})")
    open_picker(page)
    search(page, "main")
    key(page, "Escape")
    assert page.eval("!document.querySelector('.pop') && document.activeElement.matches('.chip.branch')")
    open_picker(page)
    assert page.eval("document.querySelectorAll('.branch-list button').length") == 205
    assert page.eval("document.querySelector('.branches-menu input').value") == ""
    click(page, CHIP)
    assert page.eval("!document.querySelector('.pop')")
    open_picker(page)
    click(page, "#input")
    assert page.eval("!document.querySelector('.pop') && document.activeElement === input")
    open_picker(page)
    key(page, "Tab", 8)
    assert page.eval("!document.querySelector('.pop')")
    open_picker(page)
    page.set_viewport(320, 600)
    assert page.eval("!document.querySelector('.pop')")
    for existing in (True, False):
        if not existing:
            page.eval(f"openFolder({json.dumps(str(client.hub.cwd))})")
            page.eval("freehandPanels.refresh({pr:false})")
        for width, height in ((390, 600), (640, 360)):
            page.set_viewport(width, height)
            open_picker(page)
            assert in_view(page)
            key(page, "ArrowUp")
            assert page.eval("document.activeElement.title") == "main"
            search(page, "main")
            assert in_view(page)
            review_screenshots(page, f"branches-{existing}-{width}")
            key(page, "Escape")
    assert not page.exceptions


def test_only_current_branch_still_offers_actions_and_localized_search(client, chrome_page):
    page = chrome_page
    repo(client.hub.cwd)
    start(page, client, wb.create(client))
    page.eval("freehandPanels.refresh({pr:false})")
    page.eval("document.documentElement.lang = 'zh-CN'")
    open_picker(page)
    assert page.eval("document.querySelector('.branches-menu input').placeholder") == "搜索分支"
    assert page.eval("document.querySelector('.branch-list').textContent") == "没有其他分支"
    key(page, "ArrowDown")
    key(page, "Enter")
    assert page.eval("Boolean(document.querySelector('.branches-menu')) && !dialog.open")
    assert page.eval("document.querySelector('.branch-after').textContent") == "新建分支…打开 Git 面板"
    click(page, ".branch-after button")
    page.wait_for("dialog.open")
    assert "新建分支" in page.eval("dialog.textContent")
    assert not page.exceptions


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_branch_chip_keeps_its_identity_and_keyboard_focus_in_a_narrow_composer(client, chrome_page, theme):
    cwd, page = client.hub.cwd, chrome_page
    repo(cwd)
    branch = "feature/a-long-branch-name-for-the-narrow-composer"
    worktree = "feature/a-long-worktree-name-for-the-narrow-composer"
    wb.git(cwd, "switch", "-c", branch)
    status, data = client.request("/api/sessions", {"cwd": str(cwd), "worktree": {"branch": worktree}})
    assert status == 200, data
    pending = "feature/a-long-planned-branch-name-for-the-narrow-composer"
    page.set_viewport(320, 600)
    cases = ((wb.create(client), branch, "", ""), (data["id"], worktree, "", " · worktree"),
             (None, pending, "New worktree · ", ""))
    for sid, name, prefix, suffix in cases:
        if sid is None:
            page.eval(f"openFolder({json.dumps(str(cwd))})")
            page.wait_for("!view.session && Boolean(view.cwd)")
            page.eval("freehandPanels.refresh({pr:false})")
            open_picker(page)
            click(page, ".branch-before button:nth-of-type(2)")
            page.wait_for("dialog.open")
            page.eval("dialog.querySelector('input').select()")
            page.call("Input.insertText", {"text": pending})
            key(page, "Enter")
            page.wait_for("!dialog.open && Boolean(view.nextWorktree)")
            assert page.eval("freehandNewSession()") == {"worktree": {"branch": pending, "base": branch}}
        else:
            start(page, client, sid)
        page.eval(f"applyTheme({json.dumps(theme)}); freehandPanels.refresh({{pr:false}})")
        chip = f"document.querySelector({json.dumps(CHIP)})"
        label = json.dumps(f"Branch: {prefix}{name}{suffix}")
        page.wait_for(f"{chip}.getAttribute('aria-label') === {label}")
        layout = page.eval(f"""(() => {{
          const button = {chip}, style = getComputedStyle(button);
          const name = button.querySelector('.branch-name'), kind = button.querySelector('.branch-kind');
          const icons = [...button.querySelectorAll('.i')];
          const violet = style.getPropertyValue('--violet').trim();
          const expected = 'rgb(' + violet.slice(1).match(/../g).map(pair => parseInt(pair, 16)).join(', ') + ')';
          const canvas = document.createElement('canvas').getContext('2d');
          canvas.font = getComputedStyle(name).font;
          const minWidth = canvas.measureText(name.textContent.slice(0, 4) + '…').width;
          const chevron = icons.at(-1).getBoundingClientRect(), bounds = button.getBoundingClientRect();
          const model = document.querySelector('#model');
          return {{
            violet: style.color === expected && icons.every(icon => getComputedStyle(icon).stroke === expected),
            visiblePrefix: name.getBoundingClientRect().width >= minWidth,
            truncated: name.clientWidth < name.scrollWidth,
            noOverlap: name.getBoundingClientRect().right <= chevron.left
              && (!kind || kind.getBoundingClientRect().right <= chevron.left) && chevron.right <= bounds.right,
            beforeModel: !model.getClientRects().length || bounds.right <= model.getBoundingClientRect().left,
          }};
        }})()""")
        assert all(layout.values()), (theme, prefix + name + suffix, layout)
        assert page.eval(f"{chip}.textContent === {json.dumps(prefix + name + suffix)}")
        assert page.eval(f"{chip}.getAttribute('aria-expanded') === 'false'")
        page.eval("document.querySelector('#attach').focus()")
        key(page, "Tab")
        assert page.eval(f"""(() => {{
          const button = {chip}, style = getComputedStyle(button);
          return button.matches(':focus-visible') && style.outlineWidth === '2px' && style.outlineColor === style.color;
        }})()""")
        key(page, "Enter")
        page.wait_for("document.activeElement.matches('.branches-menu input')")
        assert page.eval(f"{chip}.getAttribute('aria-expanded') === 'true'")
        key(page, "Escape")
        assert page.eval(f"{chip}.matches(':focus-visible') && {chip}.getAttribute('aria-expanded') === 'false'")
    assert not page.exceptions
