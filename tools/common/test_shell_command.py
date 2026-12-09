"""Tests of the reader of a shell command — run with `tools/py -m unittest tools/common/test_shell_command.py`."""

import ast
import importlib.util
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("shell_command_under_test", HERE / "shell_command.py")
S = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = S
spec.loader.exec_module(S)


def texts(command: str) -> list[str]:
    return [w.text if isinstance(w, S.Word) else f"<{w.kind}>" for w in S.words(command)]


def program_of(command: str) -> tuple[str | None, bool]:
    [seg], _odd = S.segments(S.words(command))
    i, prefixed = S.program_at(seg.words)
    return (S.base(seg.words[i].text) if i is not None else None), prefixed


class Words(unittest.TestCase):
    def test_quotes_come_off_and_the_word_remembers_them(self):
        ws = S.words("""echo 'a b' "c d" e""")
        self.assertEqual([(w.text, w.quoted) for w in ws], [("echo", False), ("a b", True), ("c d", True), ("e", False)])

    def test_an_escaped_quote_inside_double_quotes_stays_in_the_word(self):
        self.assertEqual(texts(r'echo "say \"hi\" \\ done"'), ["echo", 'say "hi" \\ done'])

    def test_breaks_split_simple_commands(self):
        self.assertEqual(texts("a && b || c; d | e & f"),
                         ["a", "<&&>", "b", "<||>", "c", "<;>", "d", "<|>", "e", "<&>", "f"])

    def test_a_redirection_is_no_break(self):
        self.assertEqual(texts("make 2>&1 | tee log &> out"), ["make", "2>&1", "<|>", "tee", "log", "&>", "out"])

    def test_a_substitution_opens_and_a_parenthesis_closes(self):
        self.assertEqual(texts("echo $(date) (cd x)"), ["echo", "<$(>", "date", "<)>", "<(>", "cd", "x", "<)>"])

    def test_a_continued_line_joins(self):
        self.assertEqual(texts("a \\\n b"), ["a", "b"])
        self.assertEqual(texts("a `\n b"), ["a", "b"])

    def test_the_items_of_a_list_in_code_are_words(self):
        self.assertEqual(texts('["claude", "-p"]'), ["claude", "-p"])

    def test_an_empty_quoted_word_is_still_a_word(self):
        self.assertEqual([(w.text, w.quoted) for w in S.words("echo ''")], [("echo", False), ("", True)])

    def test_a_here_document_is_one_quoted_word_of_the_command_that_owns_it(self):
        command = "git commit -F - <<'EOF'\nfix: rm old\n\nEOF\ngit push"
        self.assertEqual(texts(command), ["git", "commit", "-F", "-", "fix: rm old\n", "<\n>", "git", "push"])
        body = [w for w in S.words(command) if isinstance(w, S.Word) and w.heredoc]
        self.assertEqual([(w.text, w.quoted) for w in body], [("fix: rm old\n", True)])
        self.assertFalse(any(w.heredoc for w in S.words("rm x") if isinstance(w, S.Word)))

    def test_a_here_document_takes_its_forms(self):
        self.assertEqual(texts("cat <<-EOF > out\n\tindented\n\tEOF\necho done"),
                         ["cat", ">", "out", "indented", "<\n>", "echo", "done"])
        self.assertEqual(texts("cat <<A <<B\na1\nA\nb1\nB\n"), ["cat", "a1", "b1", "<\n>"])
        self.assertEqual(texts('cat << "END"\nx\nEND'), ["cat", "x", "<\n>"])
        self.assertEqual(texts("cat <<\\EOF\nx\nEOF"), ["cat", "x", "<\n>"])
        self.assertEqual(texts("cat <<EOF\nnever closed"), ["cat", "never closed", "<\n>"])
        self.assertEqual(texts("cat <<EOF"), ["cat"])

    def test_a_here_string_and_a_redirection_are_words(self):
        self.assertEqual(texts("cat <<< here"), ["cat", "<<<", "here"])
        self.assertEqual(texts("cat < in > out"), ["cat", "<", "in", ">", "out"])

    def test_a_backslash_escapes_only_when_asked(self):
        self.assertEqual(texts(r"find . -exec rm {} \;"), ["find", ".", "-exec", "rm", "{}", "\\", "<;>"])
        ws = S.words(r"find . -name \*.md -exec rm {} \; -print", escapes=True)
        self.assertEqual([w.text for w in ws], ["find", ".", "-name", "*.md", "-exec", "rm", "{}", ";", "-print"])
        self.assertTrue(ws[3].quoted and ws[7].quoted)
        self.assertEqual([(w.text, w.quoted) for w in S.words(r"rm a\ b c", escapes=True)],
                         [("rm", False), ("a b", True), ("c", False)])

    def test_braces_and_brackets_of_a_word_hold_together(self):
        self.assertEqual(texts("rm {new,old}.md a[12].txt x{1..3} {}"), ["rm", "{new,old}.md", "a[12].txt", "x{1..3}", "{}"])
        self.assertEqual(texts('["claude", "-p"] f(a, b)'), ["claude", "-p", "f", "<(>", "a", "b", "<)>"])


class Segments(unittest.TestCase):
    def segs(self, command: str):
        return S.segments(S.words(command))

    def test_each_simple_command_knows_its_breaks_and_depth(self):
        segs, odd = self.segs("a && (b; c) || d")
        self.assertFalse(odd)
        self.assertEqual([[w.text for w in s.words] for s in segs], [["a"], ["b"], ["c"], ["d"]])
        self.assertEqual([s.depth for s in segs], [0, 1, 1, 0])
        self.assertEqual([s.after for s in segs], ["&&", ";", ")", None])
        self.assertEqual(segs[1].before, ["&&", "("])
        self.assertEqual(segs[3].before, [")", "||"])

    def test_a_closer_with_no_opener_makes_the_nesting_unreadable(self):
        self.assertTrue(self.segs("a ) b")[1])

    def test_a_backtick_and_a_case_make_the_nesting_unreadable(self):
        self.assertTrue(self.segs("echo `date`")[1])
        self.assertTrue(self.segs("case x in a) echo 1;; esac")[1])

    def test_a_quoted_case_is_only_a_word(self):
        self.assertFalse(self.segs("echo 'case'")[1])

    def test_no_words_no_segments(self):
        self.assertEqual(self.segs(""), ([], False))
        self.assertEqual(self.segs(" ; && "), ([], False))


class Programs(unittest.TestCase):
    def test_the_program_of_a_plain_command(self):
        self.assertEqual(program_of("ls -la"), ("ls", False))

    def test_assignments_and_wrappers_are_skipped(self):
        self.assertEqual(program_of("FOO=1 BAR=2 rm x"), ("rm", True))
        self.assertEqual(program_of("sudo -n rm x"), ("rm", False))
        self.assertEqual(program_of("timeout 5 rm x"), ("rm", False))
        self.assertEqual(program_of("env -i FOO=1 rm x"), ("rm", True))
        self.assertEqual(program_of("nohup nice rm x"), ("rm", False))

    def test_a_quoted_assignment_is_a_program(self):
        self.assertEqual(program_of("'A=1' x"), ("a=1", False))

    def test_assignments_alone_have_no_program(self):
        [seg], _ = S.segments(S.words("A=1 B=2"))
        self.assertEqual(S.program_at(seg.words), (None, True))

    def test_base_takes_the_last_part_of_a_path_without_the_extension(self):
        for text, name in (("/usr/bin/rm", "rm"), ("C:\\Tools\\Rm.EXE", "rm"), ("git.cmd", "git"),
                           ("run.bat", "run"), ("script.sh", "script.sh")):
            with self.subTest(text=text):
                self.assertEqual(S.base(text), name)


class InlineCode(unittest.TestCase):
    def code(self, command: str) -> str | None:
        [seg], _ = S.segments(S.words(command))
        i, _prefixed = S.program_at(seg.words)
        return S.inline_code(seg.words, i)

    def test_the_code_a_shell_gets(self):
        self.assertEqual(self.code('bash -c "rm x"'), "rm x")
        self.assertEqual(self.code("zsh -c 'ls; rm x'"), "ls; rm x")
        self.assertEqual(self.code('pwsh -Command "Remove-Item x"'), "Remove-Item x")

    def test_the_code_an_interpreter_gets(self):
        self.assertEqual(self.code('perl -e "print 1"'), "print 1")
        self.assertEqual(self.code("node -e 'x()'"), "x()")

    def test_cmd_takes_every_word_after_the_switch_unless_it_is_quoted(self):
        self.assertEqual(self.code("cmd /c del x.txt"), "del x.txt")
        self.assertEqual(self.code('cmd /c "del x.txt"'), "del x.txt")

    def test_no_code_when_there_is_no_switch_or_nothing_follows_it(self):
        self.assertIsNone(self.code("bash script.sh"))
        self.assertIsNone(self.code("bash -c"))
        self.assertIsNone(self.code("ls -c x"))

    def test_a_shell_or_an_interpreter_reading_its_input_gets_the_here_document(self):
        self.assertEqual(self.code("bash <<'EOF'\nrm x\nEOF"), "rm x")
        self.assertEqual(self.code("bash -s <<EOF\nrm y\nEOF"), "rm y")
        self.assertEqual(self.code("tools/py - <<EOF\nprint(1)\nEOF"), "print(1)")
        self.assertEqual(self.code("bash -c 'rm z' <<EOF\ndata\nEOF"), "rm z")
        self.assertIsNone(self.code("bash script.sh <<EOF\ninput\nEOF"))
        self.assertIsNone(self.code("git commit -F - <<EOF\nrm x\nEOF"))


class Library(unittest.TestCase):
    def test_it_imports_nothing_but_the_standard_library(self):
        tree = ast.parse((HERE / "shell_command.py").read_text(encoding="utf-8"))
        imported = {(a.name if isinstance(n, ast.Import) else n.module).split(".")[0]
                    for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
        self.assertEqual(imported - set(sys.stdlib_module_names), set())

    def test_it_reads_text_and_nothing_else(self):
        self.assertEqual(S.words("rm x"), S.words("rm x"))
        self.assertEqual(S.segments(S.words("rm x"))[0][0].words, S.words("rm x"))


if __name__ == "__main__":
    unittest.main()
