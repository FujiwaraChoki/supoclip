//! How long an MP4 or MOV file is, from its header. Other files are measured by the server.

use std::{fs::File, io::{Read, Seek, SeekFrom}, path::Path};

pub fn seconds(path: &Path) -> Option<f64> {
    let mut f = File::open(path).ok()?;
    let end = f.metadata().ok()?.len();
    let (from, to) = find(&mut f, 0, end, b"moov")?;
    let (at, _) = find(&mut f, from, to, b"mvhd")?;
    let mut b = [0; 32];
    f.seek(SeekFrom::Start(at)).ok()?;
    f.read_exact(&mut b).ok()?;
    let word = |i: usize| u32::from_be_bytes([b[i], b[i + 1], b[i + 2], b[i + 3]]);
    // Times take 8 bytes instead of 4 in the newer version. All ones: not known.
    let (scale, time) = match (b[0], word(16)) {
        (1, _) => (word(20), u64::from(word(24)) << 32 | u64::from(word(28))),
        (_, u32::MAX) => return None,
        (_, t) => (word(12), t.into()),
    };
    (scale > 0 && time > 0 && time != u64::MAX).then(|| time as f64 / f64::from(scale))
}
/// Where the content of a box starts and ends, among those next to each other in a part of the file.
fn find(f: &mut File, mut at: u64, end: u64, name: &[u8; 4]) -> Option<(u64, u64)> {
    // A broken file must not keep anybody waiting.
    for _ in 0..4096 {
        let mut head = [0; 8];
        f.seek(SeekFrom::Start(at)).ok()?;
        f.read_exact(&mut head).ok()?;
        let (size, start) = match u32::from_be_bytes([head[0], head[1], head[2], head[3]]) {
            0 => (end.checked_sub(at)?, 8),
            1 => {
                let mut long = [0; 8];
                f.read_exact(&mut long).ok()?;
                (u64::from_be_bytes(long), 16)
            }
            n => (n.into(), 8),
        };
        let next = at.checked_add(size).filter(|n| size >= start && *n <= end)?;
        if &head[4..] == name {
            return Some((at + start, next));
        }
        at = next;
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    fn boxed(name: &[u8; 4], inside: &[u8]) -> Vec<u8> {
        [&(inside.len() as u32 + 8).to_be_bytes(), name.as_slice(), inside].concat()
    }

    #[test]
    fn reads_the_length() {
        let at = std::env::temp_dir().join(format!("supoclip-length-{}.mp4", std::process::id()));
        let mut old = vec![0; 100];
        old[12..16].copy_from_slice(&600u32.to_be_bytes());
        old[16..20].copy_from_slice(&54_300u32.to_be_bytes());
        let mut new = vec![0; 112];
        new[0] = 1;
        new[20..24].copy_from_slice(&1000u32.to_be_bytes());
        new[24..32].copy_from_slice(&90_500u64.to_be_bytes());
        for (head, wanted) in [(old, Some(90.5)), (new, Some(90.5)), (vec![0; 100], None)] {
            let film = [boxed(b"ftyp", b"isom"), boxed(b"mdat", &[7; 50]), boxed(b"moov", &boxed(b"mvhd", &head))].concat();
            std::fs::write(&at, film).unwrap();
            assert_eq!(seconds(&at), wanted);
        }
        std::fs::write(&at, [9; 200]).unwrap();
        assert_eq!(seconds(&at), None);
        _ = std::fs::remove_file(&at);
    }
}
