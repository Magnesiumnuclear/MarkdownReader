//! PowerShell 的斷詞，給程式碼區塊上色用。
//!
//! 語法集裡的 PowerShell 要用 C 寫的正規式引擎，這裡自己斷詞，不加套件。哪些字算哪一類照原版
//! （Pygments 的 `PowerShellLexer`，詞表也取自那裡），包括它的怪規則：`ForEach-Object` 是關鍵字 `ForEach`
//! 接一般文字，字串裡的 `$name` 不另外上色。每一段都只往前掃一次，很長的內容也是線性時間。

use std::ops::Range;

/// 一段程式碼的類別。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    /// 不上色：一般名稱、參數（`-Path`）、數字、標點、空白
    Plain,
    Comment,
    /// 說明註解裡的段落名稱（`.SYNOPSIS`）
    Doc,
    Str,
    /// 雙引號字串裡的跳脫（`` `n ``）
    Escape,
    Variable,
    Keyword,
    /// `-eq`、`-and` 這類
    Operator,
    /// `Get-ChildItem` 這種「動詞-名詞」，以及後面接空白的別名（`cd`、`ls`）
    Command,
    /// `[string]` 這類
    Type,
}

#[rustfmt::skip]
const KEYWORDS: &[&str] = &[
    "while", "validateset", "validaterange", "validatepattern", "validatelength", "validatecount", "until", "trap",
    "switch", "return", "ref", "process", "param", "parameter", "in", "if", "function", "foreach", "for", "finally",
    "filter", "end", "elseif", "else", "dynamicparam", "do", "default", "continue", "cmdletbinding", "break", "begin",
    "alias", "mandatory", "parametersetname", "position", "valuefrompipeline", "valuefrompipelinebypropertyname",
    "valuefromremainingarguments", "helpmessage", "try", "catch", "throw",
];

#[rustfmt::skip]
const OPERATORS: &[&str] = &[
    "and", "as", "band", "bnot", "bor", "bxor", "casesensitive", "ccontains", "ceq", "cge", "cgt", "cle", "clike",
    "clt", "cmatch", "cne", "cnotcontains", "cnotlike", "cnotmatch", "contains", "creplace", "eq", "exact", "f",
    "file", "ge", "gt", "icontains", "ieq", "ige", "igt", "ile", "ilike", "ilt", "imatch", "ine", "inotcontains",
    "inotlike", "inotmatch", "ireplace", "is", "isnot", "le", "like", "lt", "match", "ne", "not", "notcontains",
    "notlike", "notmatch", "or", "regex", "replace", "wildcard",
];

#[rustfmt::skip]
const VERBS: &[&str] = &[
    "write", "where", "watch", "wait", "use", "update", "unregister", "unpublish", "unprotect", "unlock", "uninstall",
    "undo", "unblock", "trace", "test", "tee", "take", "sync", "switch", "suspend", "submit", "stop", "step", "start",
    "split", "sort", "skip", "show", "set", "send", "select", "search", "scroll", "save", "revoke", "resume",
    "restore", "restart", "resolve", "resize", "reset", "request", "repair", "rename", "remove", "register", "redo",
    "receive", "read", "push", "publish", "protect", "pop", "ping", "out", "optimize", "open", "new", "move", "mount",
    "merge", "measure", "lock", "limit", "join", "invoke", "install", "initialize", "import", "hide", "group",
    "grant", "get", "format", "foreach", "find", "export", "expand", "exit", "enter", "enable", "edit", "dismount",
    "disconnect", "disable", "deny", "debug", "cxnew", "copy", "convertto", "convertfrom", "convert", "connect",
    "confirm", "compress", "complete", "compare", "close", "clear", "checkpoint", "block", "backup", "assert",
    "approve", "aggregate", "add",
];

#[rustfmt::skip]
const ALIASES: &[&str] = &[
    "ac", "asnp", "cat", "cd", "cfs", "chdir", "clc", "clear", "clhy", "cli", "clp", "cls", "clv", "cnsn", "compare",
    "copy", "cp", "cpi", "cpp", "curl", "cvpa", "dbp", "del", "diff", "dir", "dnsn", "ebp", "echo", "epal", "epcsv",
    "epsn", "erase", "etsn", "exsn", "fc", "fhx", "fl", "ft", "fw", "gal", "gbp", "gc", "gci", "gcm", "gcs", "gdr",
    "ghy", "gi", "gjb", "gl", "gm", "gmo", "gp", "gps", "gpv", "group", "gsn", "gsnp", "gsv", "gu", "gv", "gwmi", "h",
    "history", "icm", "iex", "ihy", "ii", "ipal", "ipcsv", "ipmo", "ipsn", "irm", "ise", "iwmi", "iwr", "kill", "lp",
    "ls", "man", "md", "measure", "mi", "mount", "move", "mp", "mv", "nal", "ndr", "ni", "nmo", "npssc", "nsn", "nv",
    "ogv", "oh", "popd", "ps", "pushd", "pwd", "r", "rbp", "rcjb", "rcsn", "rd", "rdr", "ren", "ri", "rjb", "rm",
    "rmdir", "rmo", "rni", "rnp", "rp", "rsn", "rsnp", "rujb", "rv", "rvpa", "rwmi", "sajb", "sal", "saps", "sasv",
    "sbp", "sc", "select", "set", "shcm", "si", "sl", "sleep", "sls", "sort", "sp", "spjb", "spps", "spsv", "start",
    "sujb", "sv", "swmi", "tee", "trcm", "type", "wget", "where", "wjb", "write",
];

#[rustfmt::skip]
const HELP_SECTIONS: &[&str] = &[
    "component", "description", "example", "externalhelp", "forwardhelpcategory", "forwardhelptargetname",
    "functionality", "inputs", "link", "notes", "outputs", "parameter", "remotehelprunspace", "role", "synopsis",
];

/// 把程式碼切成一段一段：連續覆蓋全部內容，相鄰的同類併成一段。
pub fn tokens(code: &str) -> Vec<(Range<usize>, Kind)> {
    let mut lexer = Lexer {
        code,
        at: 0,
        spans: Vec::new(),
        states: Vec::new(),
        checked_help: 0,
        checked_type: 0,
        no_here_string_end: false,
    };
    while lexer.at < code.len() {
        match lexer.states.last() {
            Some(State::BlockComment) => lexer.block_comment(),
            Some(State::Quoted) => lexer.quoted(),
            Some(State::HereString) => lexer.here_string(),
            Some(State::Parenthesis) | None => lexer.code(),
        }
    }
    lexer.spans
}

/// 目前在什麼裡面；都不在就是一般程式碼。
enum State {
    /// `(` 到 `)` 之間，也是一般程式碼。字串裡的 `$(…)` 要數括號才知道在哪裡結束
    Parenthesis,
    /// `<# … #>`
    BlockComment,
    /// `"…"`
    Quoted,
    /// `@"` 換行 … 換行 `"@`
    HereString,
}

struct Lexer<'a> {
    code: &'a str,
    at: usize,
    spans: Vec<(Range<usize>, Kind)>,
    states: Vec<State>,
    /// 到這裡為止的 `#` 和空白已經看過，後面不是說明註解的段落名稱：不必每一行都重掃
    checked_help: usize,
    /// 到這裡為止沒有 `]`：不必每個 `[` 都重掃
    checked_type: usize,
    /// 後面沒有 `'@` 了
    no_here_string_end: bool,
}

impl Lexer<'_> {
    fn code(&mut self) {
        let rest = &self.code[self.at..];
        let mut chars = rest.chars();
        let Some(first) = chars.next() else { return };
        let second = chars.next();
        match first {
            '(' => {
                self.states.push(State::Parenthesis);
                self.take(1, Kind::Plain);
            }
            ')' => {
                self.states.pop();
                self.take(1, Kind::Plain);
            }
            '#' => self.line_comment(rest),
            '<' if second == Some('#') => {
                self.states.push(State::BlockComment);
                self.take(2, Kind::Comment);
            }
            '@' if rest.starts_with("@\"\n") => {
                self.states.push(State::HereString);
                // 換行留給 `here_string`：空的內容只有一個換行
                self.take(2, Kind::Str);
            }
            '@' if rest.starts_with("@'\n") && !self.no_here_string_end => {
                match rest.find("\n'@") {
                    Some(end) => self.take(end + 3, Kind::Str),
                    None => self.no_here_string_end = true,
                }
            }
            '`' if matches!(second, Some('\'' | '"' | '$' | '@' | '-')) => {
                self.take(2, Kind::Plain);
            }
            '"' => {
                self.states.push(State::Quoted);
                self.take(1, Kind::Str);
            }
            // 跳脫的 `''` 看成緊鄰的兩個字串，結果一樣（雙引號裡的 `""` 也是）
            '\'' => match rest[1..].find('\'') {
                Some(end) => self.take(end + 2, Kind::Str),
                None => self.take(1, Kind::Plain),
            },
            '$' | '@' => match variable(rest) {
                Some(len) => self.take(len, Kind::Variable),
                None => self.take(1, Kind::Plain),
            },
            '-' => {
                let name = word(&rest[1..]);
                let kind = if among(name, OPERATORS) {
                    Kind::Operator
                } else {
                    Kind::Plain
                };
                self.take(1 + name.len(), kind);
            }
            '[' => self.type_name(rest),
            c if is_word(c) => {
                let (len, kind) = bare_word(rest);
                self.take(len, kind);
            }
            c => self.take(c.len_utf8(), Kind::Plain),
        }
    }

    /// `#` 到行尾；行首的 `# .SYNOPSIS` 裡段落名稱另外算一類（中間可以隔好幾行只有 `#` 的）。
    fn line_comment(&mut self, rest: &str) {
        let line_start = self.at == 0 || self.code.as_bytes()[self.at - 1] == b'\n';
        if line_start && self.at >= self.checked_help {
            let marks = run(rest, |c| c == '#' || c.is_whitespace());
            if let Some(section) = help_section(&rest[marks..]) {
                self.take(marks, Kind::Comment);
                self.take(section, Kind::Doc);
                let line = run(&rest[marks + section..], |c| c != '\n');
                self.take(line, Kind::Comment);
                return;
            }
            self.checked_help = self.at + marks;
        }
        self.take(run(rest, |c| c != '\n'), Kind::Comment);
    }

    /// `[string]`：到同一串合法字元裡的最後一個 `]`，所以 `[a] [b]` 連在一起。
    fn type_name(&mut self, rest: &str) {
        let inside = &rest[1..];
        if self.at >= self.checked_type && inside.starts_with(|c| c == '[' || starts_name(c)) {
            let len = run(inside, |c| is_word(c) || ". `,[]".contains(c));
            if let Some(end) = inside[..len].rfind(']') {
                self.take(end + 2, Kind::Type);
                return;
            }
            self.checked_type = self.at + 1 + len;
        }
        self.take(1, Kind::Plain);
    }

    fn block_comment(&mut self) {
        let rest = &self.code[self.at..];
        if rest.starts_with("#>") {
            self.states.pop();
            self.take(2, Kind::Comment);
        } else if let Some(section) = help_section(rest) {
            self.take(section, Kind::Doc);
        } else {
            // 第一個字一定吃掉（可能就是 `#` 或 `.`），再到下一個可能有意義的字
            let first = rest.chars().next().map_or(0, char::len_utf8);
            let more = run(&rest[first..], |c| !matches!(c, '#' | '.'));
            self.take(first + more, Kind::Comment);
        }
    }

    fn quoted(&mut self) {
        let rest = &self.code[self.at..];
        let second = rest.chars().nth(1);
        match rest.as_bytes()[0] {
            b'`' if second.is_some_and(|c| "0abfnrtv'\"$`".contains(c.to_ascii_lowercase())) => {
                self.take(2, Kind::Escape);
            }
            b'$' if second == Some('(') => self.subexpression(),
            b'"' => {
                self.states.pop();
                self.take(1, Kind::Str);
            }
            b'`' | b'$' => self.take(1, Kind::Str),
            _ => self.take(run(rest, |c| !matches!(c, '$' | '`' | '"')), Kind::Str),
        }
    }

    fn here_string(&mut self) {
        let rest = &self.code[self.at..];
        if rest.starts_with("\n\"@") {
            self.states.pop();
            self.take(3, Kind::Str);
        } else if rest.starts_with("$(") {
            self.subexpression();
        } else {
            let first = rest.chars().next().map_or(0, char::len_utf8);
            let more = run(&rest[first..], |c| !matches!(c, '\n' | '$'));
            self.take(first + more, Kind::Str);
        }
    }

    /// 字串裡的 `$(…)`，裡面又是一般程式碼。
    fn subexpression(&mut self) {
        self.states.push(State::Parenthesis);
        self.take(2, Kind::Plain);
    }

    fn take(&mut self, len: usize, kind: Kind) {
        let range = self.at..self.at + len;
        self.at = range.end;
        match self.spans.last_mut() {
            Some((last, previous)) if *previous == kind => last.end = range.end,
            _ if len > 0 => self.spans.push((range, kind)),
            _ => {}
        }
    }
}

fn is_word(c: char) -> bool {
    c == '_' || c.is_alphanumeric()
}

fn starts_name(c: char) -> bool {
    c == '_' || c.is_ascii_alphabetic()
}

/// 開頭有幾個位元組符合 `wanted`。
fn run(text: &str, wanted: impl Fn(char) -> bool) -> usize {
    text.find(|c| !wanted(c)).unwrap_or(text.len())
}

/// 開頭那一串文字、數字、底線。
fn word(text: &str) -> &str {
    &text[..run(text, is_word)]
}

fn among(name: &str, list: &[&str]) -> bool {
    list.iter().any(|known| known.eq_ignore_ascii_case(name))
}

/// `.SYNOPSIS` 這種段落名稱的長度（後面接著別的字也算，和原版一樣）。
fn help_section(text: &str) -> Option<usize> {
    let name = text.strip_prefix('.')?;
    HELP_SECTIONS
        .iter()
        .find(|section| {
            name.get(..section.len())
                .is_some_and(|start| start.eq_ignore_ascii_case(section))
        })
        .map(|section| 1 + section.len())
}

/// `$name`、`$env:PATH`、`@args` 的長度。
fn variable(text: &str) -> Option<usize> {
    let sign = if text.starts_with("@@") { 2 } else { 1 };
    let name = word(&text[sign..]);
    let after = &text[sign + name.len()..];
    if among(name, &["global", "script", "private", "env"])
        && let Some(scoped) = after.strip_prefix(':').map(word)
        && !scoped.is_empty()
    {
        return Some(sign + name.len() + 1 + scoped.len());
    }
    (!name.is_empty()).then_some(sign + name.len())
}

/// 以文字開頭的一段：關鍵字、指令、別名或一般名稱。
fn bare_word(text: &str) -> (usize, Kind) {
    let name = word(text);
    let after = &text[name.len()..];
    if among(name, KEYWORDS) {
        return (name.len(), Kind::Keyword);
    }
    // `function global:Name`
    if among(name, &["global", "local"])
        && after
            .strip_prefix(':')
            .is_some_and(|rest| rest.starts_with(is_word))
    {
        return (name.len() + 1, Kind::Keyword);
    }
    if among(name, VERBS)
        && let Some(noun) = after.strip_prefix('-').map(word)
        && noun.starts_with(starts_name)
    {
        return (name.len() + 1 + noun.len(), Kind::Command);
    }
    if among(name, ALIASES) && after.starts_with(char::is_whitespace) {
        return (name.len(), Kind::Command);
    }
    (name.len(), Kind::Plain)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 每個字換成類別的字母，空白照留（和 `tools/gen_powershell.py` 的寫法一樣）。
    fn marked(code: &str) -> String {
        let mut out = String::new();
        let mut at = 0;
        for (range, kind) in tokens(code) {
            assert_eq!(range.start, at, "連續覆蓋");
            at = range.end;
            let letter = match kind {
                Kind::Plain => '.',
                Kind::Comment => 'c',
                Kind::Doc => 'd',
                Kind::Str => 's',
                Kind::Escape => 'e',
                Kind::Variable => 'v',
                Kind::Keyword => 'k',
                Kind::Operator => 'o',
                Kind::Command => 'f',
                Kind::Type => 't',
            };
            out.extend(
                code[range]
                    .chars()
                    .map(|c| if c.is_whitespace() { c } else { letter }),
            );
        }
        assert_eq!(at, code.len(), "蓋到結尾");
        out
    }

    #[test]
    fn every_character_gets_the_class_pygments_gives_it() {
        let normal = |text: &str| text.replace("\r\n", "\n");
        let code = normal(include_str!("../tests/data/powershell.ps1"));
        let expected = normal(include_str!("../tests/data/powershell.txt"));
        for ((source, ours), expected) in code
            .lines()
            .zip(marked(&code).lines())
            .zip(expected.lines())
        {
            assert_eq!(ours, expected, "{source}");
        }
        assert_eq!(code.lines().count(), expected.lines().count());
    }

    #[test]
    fn unfinished_pieces_do_not_swallow_what_they_should_not() {
        for (code, expected) in [
            // 沒有收尾的單引號不是字串
            ("'a''b", "sss.."),
            ("'a if", ".. kk"),
            ("@'\n$a", "..\nvv"),
            ("\"a $(ls ", "ss ..ff "),
            ("\"a if", "ss ss"),
            ("<# if", "cc cc"),
            ("@\"\n$a", "ss\nss"),
            // 空的 here-string（原版要多一個換行才認得，後面會整片變成字串）
            ("@\"\n\"@ if", "ss\nss kk"),
            ("@'\n'@ if", "ss\nss kk"),
            // 原版把緊接文字的 % 和 ? 當成關鍵字
            ("10%of ?x", "..... .."),
            ("a) if", ".. kk"),
            ("", ""),
        ] {
            assert_eq!(marked(code), expected, "{code:?}");
        }
    }

    #[test]
    fn long_hostile_input_stays_linear() {
        let start = std::time::Instant::now();
        for piece in [
            "#\n", "[a", "@'\n", "'", "\"$(", "<#", "`", "(", "\"", "-", "@@", "$env:", ".n",
        ] {
            // 找 `'@` 比逐字看快得多，要更長才看得出不是線性
            let count = if piece == "@'\n" { 200_000 } else { 30_000 };
            for before in ["", "<#", "\"", "@\"\n"] {
                let code = before.to_owned() + &piece.repeat(count);
                let end = tokens(&code).last().map(|(range, _)| range.end);
                assert_eq!(end, Some(code.len()), "{before:?} {piece:?}");
            }
        }
        assert!(start.elapsed().as_secs_f32() < 5.0, "{:?}", start.elapsed());
    }
}
