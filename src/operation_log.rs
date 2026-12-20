use std::io::Write;
use std::path::PathBuf;
use std::sync::Mutex;

static LOG_LOCK: Mutex<()> = Mutex::new(());

pub fn log_path() -> PathBuf {
    let base = std::env::var_os("LOCALAPPDATA")
        .map(PathBuf::from)
        .or_else(|| std::env::var_os("XDG_STATE_HOME").map(PathBuf::from))
        .or_else(|| std::env::var_os("HOME").map(|home| PathBuf::from(home).join(".local/state")))
        .unwrap_or_else(std::env::temp_dir);
    path_at(base, chrono::Local::now())
}

fn path_at(base: PathBuf, now: chrono::DateTime<impl chrono::TimeZone>) -> PathBuf {
    base.join("GitMaster")
        .join("logs")
        .join(format!("operations-{}.log", now.date_naive()))
}

pub fn append(message: &str) -> std::io::Result<()> {
    let _guard = LOG_LOCK.lock().unwrap_or_else(|error| error.into_inner());
    let path = log_path();
    std::fs::create_dir_all(path.parent().expect("log directory"))?;
    let mut file = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(path)?;
    writeln!(
        file,
        "{} pid={} {}",
        chrono::Local::now().to_rfc3339(),
        std::process::id(),
        redact(message)
    )?;
    file.flush()
}

// Remove HTTP URL credentials and query parameters from Git's diagnostic output.
pub(crate) fn redact(message: &str) -> String {
    let mut output = String::new();
    for token in message.split_inclusive(char::is_whitespace) {
        if let Some(start) = token.find("://") {
            let prefix = &token[..start + 3];
            let rest = &token[start + 3..];
            let authority_end = rest.find(['/', '?', '#']).unwrap_or(rest.len());
            let rest = if let Some(at) = rest[..authority_end].rfind('@') {
                format!("[redacted]@{}", &rest[at + 1..])
            } else {
                rest.to_string()
            };
            output.push_str(prefix);
            if let Some(query) = rest.find(['?', '#']) {
                output.push_str(&rest[..query]);
                output.push_str("[redacted]");
                output.push_str(&token[token.trim_end().len()..]);
            } else {
                output.push_str(&rest);
            }
        } else {
            output.push_str(token);
        }
    }
    output
}

#[cfg(test)]
mod tests {
    #[test]
    fn daily_path_switches_at_local_midnight_across_year_and_leap_day() {
        use chrono::{DateTime, TimeDelta};
        for (before, after) in [
            ("2030-12-31T23:59:59+08:00", "2031-01-01"),
            ("2032-02-28T23:59:59-05:00", "2032-02-29"),
            ("2032-02-29T23:59:59+00:00", "2032-03-01"),
        ] {
            let time = DateTime::parse_from_rfc3339(before).unwrap();
            let root = std::path::PathBuf::from("state");
            let logs = root.join("GitMaster").join("logs");
            assert_eq!(
                super::path_at(root.clone(), time),
                logs.join(format!("operations-{}.log", &before[..10]))
            );
            assert_eq!(
                super::path_at(root, time + TimeDelta::seconds(1)),
                logs.join(format!("operations-{after}.log"))
            );
        }
    }

    #[test]
    fn url_secrets_are_removed_without_losing_error_context() {
        assert_eq!(
            super::redact("fatal: https://user:secret@host/repo?token=abc\nfailed"),
            "fatal: https://[redacted]@host/repo[redacted]\nfailed"
        );
    }
}
