//! Regenerate (or check) auto-generated files.
//!
//! The steps run one after another in the order of `STEPS`. The output of a
//! step is shown only when it fails, or with --verbose. After regenerating, the
//! files that changed are listed.

use std::collections::{BTreeSet, HashMap};
use std::hash::{DefaultHasher, Hash, Hasher};
use std::io::{self, IsTerminal, Read, Write};
use std::path::{Path, PathBuf};
use std::process::{self, Command, Stdio};
use std::time::{Duration, Instant};
use std::{env, fs};

use anyhow::{Context, Result};
use owo_colors::OwoColorize;

use crate::args::GenArgs;
use crate::helpers;

type Commands = &'static [&'static [&'static str]];

pub struct Step {
    pub name: &'static str,
    generate: Commands,
    /// default: every gen command with `--check` appended
    check: Option<Commands>,
}

impl Step {
    const fn new(name: &'static str, generate: Commands) -> Self {
        Self {
            name,
            generate,
            check: None,
        }
    }

    const fn check(self, check: Commands) -> Self {
        Self {
            check: Some(check),
            ..self
        }
    }

    fn commands(&self, check: bool) -> Vec<Vec<&'static str>> {
        match (check, self.check) {
            (false, _) => self.generate.iter().map(|cmd| cmd.to_vec()).collect(),
            (true, Some(commands)) => commands.iter().map(|cmd| cmd.to_vec()).collect(),
            (true, None) => self
                .generate
                .iter()
                .map(|cmd| {
                    let mut cmd = cmd.to_vec();
                    cmd.push("--check");
                    cmd
                })
                .collect(),
        }
    }
}

// The steps run in this order. A step must come after the steps whose outputs
// it reads: everything importing trezorlib after `protobuf` and `hsm_keys`
// (messages.py, _root_keys.py), `templates` after the steps writing into
// core/src (qstrdefsport.h.mako lists all of it) and the FIDO icons, `mocks`
// after `templates` (it reads all of core/embed/rust/src).
pub const STEPS: &[Step] = &[
    Step::new(
        "protobuf",
        &[
            &["tools/build_protobuf"],
            &["rust/trezor-client/scripts/build_protos"],
        ],
    ),
    Step::new(
        "hsm_keys",
        &[&["python", "core/tools/generate_hsm_keys.py"]],
    ),
    Step::new("icons", &[&["python", "core/tools/build_icons.py"]]),
    Step::new(
        "solana_templates",
        &[&["python", "tools/build_solana_templates.py"]],
    ),
    Step::new(
        "templates",
        &[
            &["python", "core/translations/order.py"],
            &["python", "core/translations/cli.py", "gen"],
            &["core/tools/build_templates", "-v"],
        ],
    )
    .check(&[
        &["python", "core/translations/order.py", "--check"],
        &["python", "core/translations/cli.py", "gen", "--check"],
        // fails if the stored merkle root is not up to date
        &["python", "core/translations/cli.py", "merkle-root"],
        &["core/tools/build_templates", "--check"],
    ]),
    Step::new("mocks", &[&["python", "core/tools/build_mocks"]]).check(&[
        &["python", "core/tools/build_mocks", "--check"],
        &["ruff", "check", "core/mocks/generated"],
    ]),
    Step::new(
        "vendorheader",
        &[&["python", "core/tools/generate_vendorheader.py"]],
    ),
    Step::new("bootloader_hashes", &[&["bootloader_hashes"]]),
    Step::new("lsgen", &[&["lsgen"]]),
    Step::new(
        "tropic_config",
        &[
            &["python", "core/tools/generate_tropic_model_config.py"],
            &["python", "core/tools/generate_tropic_config_docs.py"],
        ],
    ),
    Step::new(
        "prodtest_error_codes",
        &[&["python", "core/tools/prodtest_error_codes.py"]],
    ),
    Step::new(
        "certs",
        &[&["python", "core/tools/generate_certificates.py"]],
    ),
    Step::new(
        "python_doc",
        &[&["python", "python/helper-scripts/make-options-rst.py"]],
    ),
];

#[derive(Clone, Copy, PartialEq)]
enum Status {
    Ok,
    Failed,
    Skipped,
}

struct StepResult {
    status: Status,
    duration: Duration,
    /// (command, output) of every command that was run
    outputs: Vec<(String, String)>,
    /// why the step failed or was skipped
    note: String,
}

impl StepResult {
    fn skipped(note: String) -> Self {
        Self {
            status: Status::Skipped,
            duration: Duration::ZERO,
            outputs: Vec::new(),
            note,
        }
    }

    fn text(&self, root: &str, commands: bool) -> String {
        let mut text = String::new();
        for (cmd, output) in &self.outputs {
            if commands {
                text += &format!("$ {cmd}\n");
            }
            text += output;
            if !text.is_empty() && !text.ends_with('\n') {
                text.push('\n');
            }
        }
        text.replace(root, "").trim_end().to_string()
    }
}

fn run_step(step: &Step, root: &Path, check: bool) -> StepResult {
    let start = Instant::now();
    let mut result = StepResult {
        status: Status::Ok,
        duration: Duration::ZERO,
        outputs: Vec::new(),
        note: String::new(),
    };
    for cmd in step.commands(check) {
        let shown = cmd.join(" ");
        match run_command(&cmd, root) {
            Ok((status, output)) => {
                result.outputs.push((shown.clone(), output));
                if !status.success() {
                    let code = match status.code() {
                        Some(code) => format!("exit code {code}"),
                        None => status.to_string(),
                    };
                    result.status = Status::Failed;
                    result.note = format!("{shown}: {code}");
                    break;
                }
            }
            Err(err) => {
                result.outputs.push((shown.clone(), err.to_string()));
                result.status = Status::Failed;
                result.note = format!("{shown}: {err}");
                break;
            }
        }
    }
    result.duration = start.elapsed();
    result
}

/// Runs `cmd` in `root` and returns its exit status and its stdout and stderr,
/// interleaved as they were written.
fn run_command(cmd: &[&str], root: &Path) -> io::Result<(process::ExitStatus, String)> {
    let program = match cmd[0] {
        // a script path is relative to `root`; `current_dir` does not apply to it
        // on every platform
        name if name.contains('/') => root.join(name),
        name => PathBuf::from(name),
    };
    let (mut reader, writer) = io::pipe()?;
    let mut child = {
        // the command holds a copy of the pipe writer until it is dropped
        let mut command = Command::new(program);
        command
            .args(&cmd[1..])
            .current_dir(root)
            .stdin(Stdio::null())
            .stdout(writer.try_clone()?)
            .stderr(writer);
        command.spawn()?
    };
    let mut output = Vec::new();
    reader.read_to_end(&mut output)?;
    let status = child.wait()?;
    Ok((status, String::from_utf8_lossy(&output).into_owned()))
}

/// Hashes every file that differs from HEAD. None outside of a git checkout.
fn snapshot(root: &Path) -> Option<HashMap<String, Option<u64>>> {
    let output = Command::new("git")
        .args(["status", "-z", "--porcelain", "--untracked-files=all"])
        .arg("--ignore-submodules")
        .current_dir(root)
        .stderr(Stdio::null())
        .output()
        .ok()
        .filter(|output| output.status.success())?;
    let status = String::from_utf8_lossy(&output.stdout);
    let mut files = HashMap::new();
    let mut entries = status.split('\0');
    while let Some(entry) = entries.next() {
        let (Some(xy), Some(path)) = (entry.get(..2), entry.get(3..)) else {
            continue;
        };
        if xy.contains(['R', 'C']) {
            entries.next(); // original path of a rename
        }
        let hash = fs::read(root.join(path)).ok().map(|data| {
            let mut hasher = DefaultHasher::new();
            data.hash(&mut hasher);
            hasher.finish()
        });
        files.insert(path.to_string(), hash);
    }
    Some(files)
}

struct Reporter {
    total: usize,
    width: usize,
    verbosity: u8,
    tty: bool,
    color: bool,
    /// stripped from the output of the steps
    root: String,
    done: usize,
    status_shown: bool,
}

impl Reporter {
    fn mark(&self, status: Status) -> String {
        let (mark, color) = match status {
            Status::Ok => ("✓", owo_colors::AnsiColors::Green),
            Status::Failed => ("✗", owo_colors::AnsiColors::Red),
            Status::Skipped => ("-", owo_colors::AnsiColors::Yellow),
        };
        if self.color {
            mark.color(color).to_string()
        } else {
            mark.to_string()
        }
    }

    /// Shows the running step on the last line of a terminal, until it is done.
    fn step_started(&mut self, name: &str) {
        if !self.tty {
            return;
        }
        let mut out = io::stdout().lock();
        let _ = write!(out, "[{}/{}] {name}...", self.done + 1, self.total);
        let _ = out.flush();
        self.status_shown = true;
    }

    fn step_done(&mut self, name: &str, result: &StepResult) {
        self.done += 1;
        let mut out = io::stdout().lock();
        if self.status_shown {
            let _ = write!(out, "\r\x1b[K");
            self.status_shown = false;
        }
        let mut line = format!(
            "{} {name:<width$}",
            self.mark(result.status),
            width = self.width
        );
        if result.status == Status::Skipped {
            line += &" ".repeat(8);
        } else {
            line += &format!("  {:5.2}s", result.duration.as_secs_f64());
        }
        if !result.note.is_empty() {
            line += &format!("  {}", result.note);
        }
        let _ = writeln!(out, "{line}");
        if self.verbosity > 0 && result.status == Status::Ok {
            let details = result.text(&self.root, self.verbosity > 1);
            for line in details.lines() {
                if line.trim().is_empty() {
                    let _ = writeln!(out);
                } else {
                    let _ = writeln!(out, "    {line}");
                }
            }
        }
        let _ = out.flush();
    }

    fn failure(&self, name: &str, result: &StepResult) {
        println!("\n{} {name}", self.mark(Status::Failed));
        // the failing command is the last one shown, its exit code is in the note
        println!("{}", result.text(&self.root, true));
    }

    fn changed_files(&self, changed: &[&String]) {
        let limit = if self.verbosity > 0 {
            changed.len()
        } else {
            10
        };
        println!("Changed files:");
        for path in changed.iter().take(limit) {
            println!("    {path}");
        }
        if changed.len() > limit {
            println!("    ... and {} more (-v shows all)", changed.len() - limit);
        }
    }
}

pub fn generate(args: GenArgs) -> Result<()> {
    let root = helpers::workspace_dir()?
        .join("../..")
        .canonicalize()
        .context("Unable to resolve repository root")?;

    if env::var_os("IN_NIX_SHELL").is_none_or(|value| value.is_empty()) {
        // e.g. a different clang-format version formats hsm_keys.h differently
        println!("Warning: not running in nix-shell, results may differ from CI.");
    }

    let selected: Vec<&Step> = STEPS
        .iter()
        .filter(|step| args.steps.is_empty() || args.steps.iter().any(|name| name == step.name))
        .collect();

    let before = if args.check { None } else { snapshot(&root) };
    let tty = io::stdout().is_terminal();
    let mut reporter = Reporter {
        total: selected.len(),
        width: selected
            .iter()
            .map(|step| step.name.len())
            .max()
            .unwrap_or(0),
        verbosity: args.verbose,
        tty,
        color: tty && env::var_os("NO_COLOR").is_none_or(|value| value.is_empty()),
        root: format!("{}/", root.display()),
        done: 0,
        status_shown: false,
    };
    let start = Instant::now();

    let mut results: Vec<(&str, StepResult)> = Vec::new();
    let mut first_failed = None;
    for step in &selected {
        let result = match first_failed {
            // later steps may read the outputs of the failed one; checks write
            // nothing, so they all run
            Some(name) if !args.check => StepResult::skipped(format!("skipped, {name} failed")),
            _ => {
                reporter.step_started(step.name);
                run_step(step, &root, args.check)
            }
        };
        if result.status == Status::Failed && first_failed.is_none() {
            first_failed = Some(step.name);
        }
        reporter.step_done(step.name, &result);
        results.push((step.name, result));
    }

    let elapsed = start.elapsed().as_secs_f64();
    let with_status = |status: Status| -> Vec<&str> {
        results
            .iter()
            .filter(|(_, result)| result.status == status)
            .map(|(name, _)| *name)
            .collect()
    };
    let failed = with_status(Status::Failed);
    let skipped = with_status(Status::Skipped);
    for (name, result) in &results {
        if result.status == Status::Failed {
            reporter.failure(name, result);
        }
    }
    if !failed.is_empty() {
        println!();
    }

    let mut changes = String::new();
    if let (Some(before), Some(after)) = (&before, snapshot(&root)) {
        let paths: BTreeSet<&String> = before.keys().chain(after.keys()).collect();
        let changed: Vec<&String> = paths
            .into_iter()
            .filter(|path| before.get(*path) != after.get(*path))
            .collect();
        changes = match changed.len() {
            0 => "no files changed".to_string(),
            1 => "1 file changed".to_string(),
            count => format!("{count} files changed"),
        };
        if !changed.is_empty() {
            reporter.changed_files(&changed);
        }
    }
    let changes = if changes.is_empty() {
        ".".to_string()
    } else {
        format!("{}{changes}.", if failed.is_empty() { ", " } else { "; " })
    };

    if failed.is_empty() {
        println!("All {} OK in {elapsed:.1}s{changes}", results.len());
        return Ok(());
    }
    let skipped_note = if skipped.is_empty() {
        String::new()
    } else {
        format!(" (skipped: {})", skipped.join(", "))
    };
    println!(
        "{} of {} steps failed in {elapsed:.1}s: {}{skipped_note}{changes}",
        failed.len(),
        results.len(),
        failed.join(", "),
    );
    if args.check {
        println!("Run \"xtask gen\" to regenerate the files.");
    } else {
        println!(
            "Re-run them with: xtask gen {}",
            [failed, skipped].concat().join(" ")
        );
    }
    process::exit(1);
}
