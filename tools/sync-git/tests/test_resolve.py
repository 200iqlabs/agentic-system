"""resolve.py: porządek wierszy w `union-rows-bydate` — data wpisu, nie strona konfliktu —
i skalar daty w `auto`.

    tools/py -m unittest discover -s tools/sync-git/tests
"""
import importlib.util, io, os, subprocess, sys, tempfile, unittest
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(os.path.dirname(HERE), "resolve.py")

_spec = importlib.util.spec_from_file_location("resolve", TOOL)
resolve = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(resolve)

TODAY = date(2026, 10, 2)

# wiersze z konfliktu w tabeli zamkniętych `departments/EXAMPLE_DEPARTMENT/status.md`, 02.10.2026:
# nasz ma datę ISO wyłącznie w ścieżce odnośnika, oba z originu nie mają daty ISO wcale
OURS_AUDIT = ("| 🟢 | **Audyt 93 skilli — raport wysłany Bob — zamknięte 02.10; ciąg dalszy w `LABS-654`** "
              "| — | [raport](../../../outputs/business/2026-10-02-audyt-skilli/raport.md) |")
UP_508 = ("| 🟢 | **Rejestr degradacji jako dane typowane — zamknięte 02.10 (`LABS-508`)** "
          "| — | [zadanie](tasks/_archive/rejestr-degradacji.md) |")
UP_632 = ("| 🟢 | **Pominięte bramki liczone z dziennika zdarzeń — zamknięte 02.10 (`LABS-632`)** "
          "| — | [zadanie](tasks/_archive/pominiete-bramki.md) |")


def bydate(up, ou, today=TODAY):
    return resolve.union_rows("\n".join(up), "\n".join(ou), True, today=today).split("\n")


class RowOrder(unittest.TestCase):
    def test_rows_without_dates_keep_ours_first(self):
        ou = ["| `A-1` | nasze pierwsze |", "| `A-2` | nasze drugie |"]
        up = ["| `A-3` | ich pierwsze |", "| `A-4` | ich drugie |"]
        self.assertEqual(bydate(up, ou), ou + up)

    def test_undated_rows_stay_below_dated_ones(self):
        ou = ["| `A-1` | nasze bez daty |", "| `A-2` | nasze 2026-09-30 |"]
        up = ["| `A-3` | ich bez daty |", "| `A-4` | ich 2026-10-01 |"]
        self.assertEqual(bydate(up, ou), [up[1], ou[1], ou[0], up[0]])

    def test_same_date_keeps_ours_first(self):
        ou = ["| `A-1` | nasze 2026-10-01 |"]
        up = ["| `A-2` | ich 2026-10-01 |"]
        self.assertEqual(bydate(up, ou), ou + up)

    def test_newer_upstream_row_goes_on_top(self):
        ou = ["| `A-1` | nasze 2026-09-07 |"]
        up = ["| `A-2` | ich 2026-09-08 |"]
        self.assertEqual(bydate(up, ou), up + ou)

    def test_time_of_day_does_not_outrank_same_day(self):
        # data wpisu to dzień: godzina po jednej stronie nie wyprzedza naszego wiersza z tego samego dnia
        ou = ["| `A-1` | nasze 2026-10-01 |"]
        up = ["| `A-2` | ich 2026-10-01T12:00 |"]
        self.assertEqual(bydate(up, ou), ou + up)


class RowDate(unittest.TestCase):
    def test_date_only_in_link_target_is_not_the_row_date(self):
        # nasz wiersz ma datę wyłącznie w ścieżce odnośnika — liczona, wyprzedziłaby datowany wiersz z originu
        ou = ["| `A-1` | nasze bez daty | [raport](outputs/business/2026-10-01-audyt/raport.md) |"]
        up = ["| `A-2` | ich 2026-09-30 |"]
        self.assertEqual(bydate(up, ou), up + ou)

    def test_impossible_calendar_day_is_not_a_date(self):
        ou = ["| `A-1` | nasze 2026-09-30 |"]
        up = ["| `A-2` | ich 2026-09-31 |"]
        self.assertEqual(bydate(up, ou), ou + up)

    def test_feb_29_without_year_goes_to_last_leap_year(self):
        # 29.02 bez roku: ostatni rok, w którym ten dzień już minął — 2024, nie brak daty
        ou = ["| 🟢 | **Styczniowe — zamknięte 15.01.2024 (`A-1`)** | — | — |"]
        up = ["| 🟢 | **Lutowe — zamknięte 29.02 (`A-2`)** | — | — |"]
        self.assertEqual(bydate(up, ou), up + ou)
        self.assertEqual(bydate(up, ou, today=date(2028, 1, 15)), up + ou)

    def test_date_in_link_text_still_counts(self):
        # wiersz katalogu: nazwa pliku z datą jest tekstem odnośnika, nie jego celem
        ou = ["| [2026-09-28-model.md](data/2026-09-28-model.md) | notatka |"]
        up = ["| [2026-09-30-plan.md](data/2026-09-30-plan.md) | plan |"]
        self.assertEqual(bydate(up, ou), up + ou)

    def test_day_month_form_of_closed_rows(self):
        ou = ["| 🟢 | **Pierwsze — zamknięte 01.10 (`A-1`)** | — | — |"]
        up = ["| 🟢 | **Drugie — zamknięte 02.10 (`A-2`)** | — | — |"]
        self.assertEqual(bydate(up, ou), up + ou)

    def test_day_month_across_new_year(self):
        ou = ["| 🟢 | **Grudniowe — zamknięte 30.12 (`A-1`)** | — | — |"]
        up = ["| 🟢 | **Styczniowe — zamknięte 02.01 (`A-2`)** | — | — |"]
        self.assertEqual(bydate(up, ou, today=date(2027, 1, 3)), up + ou)

    def test_newest_date_mentioned_counts(self):
        ou = ["| 🟢 | **Inne — zamknięte 01.10 (`A-1`)** | — | — |"]
        up = ["| 🟢 | **Rozmowa z 30.09 podsumowana — zamknięte 02.10 (`A-2`)** | — | — |"]
        self.assertEqual(bydate(up, ou), up + ou)

    def test_future_iso_date_is_not_an_entry_date(self):
        ou = ["| `A-1` | nasze, termin 2026-11-15 |"]
        up = ["| `A-2` | ich 2026-10-01 |"]
        self.assertEqual(bydate(up, ou), up + ou)

    def test_version_numbers_are_not_dates(self):
        ou = ["| `A-1` | Claude Code 2.1.283 i wersja 1.10.12 |"]
        up = ["| `A-2` | ich 2026-10-01 |"]
        self.assertEqual(bydate(up, ou), up + ou)

    def test_iso_date_inside_longer_number_is_not_a_date(self):
        # fragment dłuższej liczby nie jest datą ISO, więc nie wyprzedza datowanego wiersza
        ou = ["| `A-1` | nasze 2026-09-30 |"]
        for number in ("12026-10-01", "2026-10-011"):
            with self.subTest(number=number):
                up = [f"| `A-2` | ich numer {number} |"]
                self.assertEqual(bydate(up, ou), ou + up)


class DateScalar(unittest.TestCase):
    """`auto`: jeden wiersz identyczny po obu stronach poza datą — zostaje nowsza data."""

    def test_newer_date_wins(self):
        self.assertEqual(resolve.date_scalar("updated: 2026-09-30", "updated: 2026-10-01"),
                         "updated: 2026-10-01")

    def test_date_inside_longer_number_is_not_a_scalar(self):
        # wartość, w której data jest tylko fragmentem liczby, nie jest skalarem daty — zostaje dla człowieka
        self.assertIsNone(resolve.date_scalar("ref: 12026-10-01", "ref: 12026-10-02"))
        self.assertIsNone(resolve.date_scalar("ref: 2026-10-011", "ref: 2026-10-021"))


class PickCommand(unittest.TestCase):
    """`pick … union-rows-bydate` na pliku z konfliktem scalania (merge: górna strona to nasza)."""

    def pick(self, ours, upstream):
        with tempfile.TemporaryDirectory() as root:
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            path = os.path.join(root, "status.md")
            io.open(path, "w", encoding="utf-8", newline="\n").write(
                "| Stan | Pozycja | Piłka | Notatka |\n|:---:|---|---|---|\n"
                f"<<<<<<< HEAD\n{chr(10).join(ours)}\n=======\n{chr(10).join(upstream)}\n>>>>>>> origin/master\n"
                "| 🟢 | **Starsze — zamknięte 30.09 (`LABS-600`)** | — | — |\n")
            r = subprocess.run([sys.executable, TOOL, "pick", path, ours[0][:30], "union-rows-bydate"],
                               cwd=root, capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(r.returncode, 0, r.stderr)
            return io.open(path, encoding="utf-8").read().splitlines()[2:-1], r.stdout

    def test_pick_puts_newest_row_on_top(self):
        rows, out = self.pick([OURS_AUDIT], [UP_508, UP_632])
        self.assertEqual(rows, [OURS_AUDIT, UP_508, UP_632])
        self.assertNotIn("bez daty wpisu", out)

    def test_pick_names_rows_without_entry_date(self):
        rows, out = self.pick(["| `A-1` | nasze bez daty |"], ["| `A-2` | ich 2026-10-01 |"])
        self.assertEqual(rows, ["| `A-2` | ich 2026-10-01 |", "| `A-1` | nasze bez daty |"])
        self.assertIn("1 wiersz(y) bez daty wpisu", out)


if __name__ == "__main__":
    unittest.main()
