//! Numbers and names as people read them.

pub fn length(seconds: f64) -> String {
    let s = seconds.max(0.0).round() as u64;
    if s >= 3600 { format!("{}:{:02}:{:02}", s / 3600, s / 60 % 60, s % 60) } else { format!("{}:{:02}", s / 60, s % 60) }
}
pub fn long(seconds: f64) -> String {
    let m = (seconds / 60.0).ceil().max(1.0) as u64;
    match (m / 60, m % 60) {
        (0, m) => format!("{m} min"),
        (h, 0) => format!("{h} h"),
        (h, m) => format!("{h} h {m} min"),
    }
}
pub fn size(bytes: u64) -> String {
    if bytes >= 1_000_000_000 { format!("{:.1} GB", bytes as f64 / 1e9) } else { format!("{} MB", (bytes / 1_000_000).max(1)) }
}
pub fn count(n: usize, one: &str) -> String {
    if n == 1 { format!("1 {one}") } else { format!("{n} {one}s") }
}
pub fn plan(id: &str) -> &str {
    match id {
        "pro" => "Pro",
        "scale" => "Creator",
        "team" => "Team",
        "self_host" => "Self-hosted",
        _ => "Free",
    }
}
/// The colour in `#rrggbb`.
pub fn color(hex: &str) -> Option<hayai::Color> {
    let hex = hex.strip_prefix('#').filter(|h| h.len() == 6)?;
    u32::from_str_radix(hex, 16).ok().map(hayai::rgb)
}

/// Whether this can be the link to a video. The server knows better, this only saves asking it.
pub fn is_link(s: &str) -> bool {
    url::Url::parse(s.trim()).is_ok_and(|u| matches!(u.scheme(), "http" | "https") && u.host_str().is_some_and(|h| h.contains('.')) && (u.path().len() > 1 || u.query().is_some()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_well() {
        assert_eq!((length(42.4), length(3723.0), long(61.0), long(7200.0)), ("0:42".into(), "1:02:03".into(), "2 min".into(), "2 h".into()));
        assert!(is_link("https://youtu.be/dQw4w9WgXcQ") && !is_link("https://youtube.com") && !is_link("cats"));
        assert_eq!((count(1, "clip"), count(0, "clip")), ("1 clip".into(), "0 clips".into()));
    }
}
