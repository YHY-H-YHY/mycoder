"""Start-up screen for choosing a provider when several are configured."""

from __future__ import annotations

from rich.text import Text
from textual.screen import Screen
from textual.widgets import OptionList, Static
from textual.widgets.option_list import Option

from mycoder.config import ProviderConfig

TITLE = "选择供应商（↑↓ 选择，Enter 确认，Esc 退出）"


class ProviderSelectScreen(Screen[ProviderConfig]):
    BINDINGS = [("escape", "app.quit", "退出")]

    def __init__(self, providers: list[ProviderConfig]) -> None:
        super().__init__()
        self.providers = providers

    def compose(self):
        yield Static(Text(TITLE), id="select-title")
        yield OptionList(*[
            Option(f"{p.name}  ·  {p.model}", id=str(i)) for i, p in enumerate(self.providers)
        ])

    def on_mount(self) -> None:
        self.query_one(OptionList).focus()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        self.dismiss(self.providers[int(event.option.id)])
