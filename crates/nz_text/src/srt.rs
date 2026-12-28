//! Đọc phụ đề `.srt` bền bỉ (chịu lỗi từng cue, tách khối theo dòng `-->`, lọc thẻ HTML/ASS,
//! chuẩn hóa mili giây theo số chữ số) và sinh `WordTiming` + `TextLayer` cho hiệu ứng karaoke.

use nz_core::{Error, Result, TextLayer, Time, WordTiming};

/// Một câu phụ đề đọc từ file `.srt`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct SrtCue {
    pub index: u32,
    pub start: Time,
    pub end: Time,
    pub text: String,
}

/// Cảnh báo khi một cue trong file `.srt` bị lỗi và được bỏ qua (không làm hỏng các cue còn lại).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct SrtWarning {
    /// Số dòng (đếm từ 1) của dòng thời gian bị lỗi.
    pub line: usize,
    pub message: String,
}

fn parse_fractional_ms(raw: &str) -> std::result::Result<i64, String> {
    let digits = raw.trim();
    if digits.is_empty() || !digits.bytes().all(|b| b.is_ascii_digit()) {
        return Err(format!("mili giây SRT không hợp lệ: `{raw}`"));
    }
    let val: i64 = match digits.len() {
        1 => digits.parse::<i64>().map_err(|_| format!("mili giây lỗi: `{raw}`"))? * 100,
        2 => digits.parse::<i64>().map_err(|_| format!("mili giây lỗi: `{raw}`"))? * 10,
        3 => digits.parse::<i64>().map_err(|_| format!("mili giây lỗi: `{raw}`"))?,
        _ => digits[..3]
            .parse::<i64>()
            .map_err(|_| format!("mili giây lỗi: `{raw}`"))?,
    };
    Ok(val)
}

fn parse_srt_timestamp(s: &str) -> std::result::Result<Time, String> {
    let s = s.trim();
    let (hms, ms) = match s.split_once(',').or_else(|| s.split_once('.')) {
        Some((lhs, rhs)) => (lhs, parse_fractional_ms(rhs)?),
        None => (s, 0),
    };
    let mut parts = hms.split(':');
    let (Some(hs), Some(ms_p), Some(ss), None) =
        (parts.next(), parts.next(), parts.next(), parts.next())
    else {
        return Err(format!("mốc thời gian SRT sai định dạng HH:MM:SS: `{s}`"));
    };
    let h: i64 = hs.trim().parse().map_err(|_| format!("giờ SRT không hợp lệ: `{s}`"))?;
    let m: i64 = ms_p.trim().parse().map_err(|_| format!("phút SRT không hợp lệ: `{s}`"))?;
    let sec: i64 = ss.trim().parse().map_err(|_| format!("giây SRT không hợp lệ: `{s}`"))?;
    if h < 0 || !(0..60).contains(&m) || !(0..60).contains(&sec) || !(0..1000).contains(&ms) {
        return Err(format!("mốc thời gian SRT ngoài phạm vi: `{s}`"));
    }
    let total_ms = ((h * 60 + m) * 60 + sec) * 1000 + ms;
    Ok(Time::from_micros(total_ms * 1000))
}

fn is_pure_digits(s: &str) -> bool {
    let t = s.trim();
    !t.is_empty() && t.bytes().all(|b| b.is_ascii_digit())
}

fn looks_like_timing_line(line: &str) -> bool {
    let Some((lhs, rhs)) = line.split_once("-->") else {
        return false;
    };
    lhs.contains(':') && rhs.contains(':')
}

/// Lọc thẻ định dạng HTML (`<i>`, `</i>`, `<b>`, `<font ...>`, `<br>`) và thẻ ASS (`{\an8}`, `{\i1}`)
/// trong văn bản phụ đề, giữ nguyên biểu thức thông thường (ví dụ `a < 5`).
pub fn strip_subtitle_tags(input: &str) -> String {
    let mut out = String::with_capacity(input.len());
    let bytes = input.as_bytes();
    let mut i = 0usize;

    while i < bytes.len() {
        // Thẻ ASS: `{\...}`
        if bytes[i] == b'{' && i + 1 < bytes.len() && bytes[i + 1] == b'\\' {
            if let Some(rel_end) = input[i..].find('}') {
                i += rel_end + 1;
                continue;
            }
        }
        // Thẻ HTML: `<tag...>` hoặc `</tag>` với ký tự sau `<` là chữ cái ASCII hoặc `/`
        if bytes[i] == b'<'
            && i + 1 < bytes.len()
            && (bytes[i + 1].is_ascii_alphabetic() || bytes[i + 1] == b'/')
        {
            if let Some(rel_end) = input[i..].find('>') {
                let tag = &input[i + 1..i + rel_end];
                let tag_name = tag.trim().trim_start_matches('/').split_whitespace().next().unwrap_or("");
                if tag_name.eq_ignore_ascii_case("br") || tag_name.eq_ignore_ascii_case("br/") {
                    out.push('\n');
                }
                i += rel_end + 1;
                continue;
            }
        }
        // Chép 1 ký tự UTF-8 hợp lệ
        let ch = input[i..].chars().next().unwrap();
        out.push(ch);
        i += ch.len_utf8();
    }

    // Dọn khoảng trắng thừa ở từng dòng sau khi gỡ thẻ
    out.lines()
        .map(str::trim)
        .filter(|l| !l.is_empty())
        .collect::<Vec<_>>()
        .join("\n")
}

/// Phân tích chuỗi `.srt` theo dòng `-->`, trả về `(danh_sách_cue_hợp_lệ, danh_sách_cảnh_báo)`.
///
/// - Không bị gộp nhầm khi dòng phân cách chỉ chứa dấu cách hoặc thiếu dòng trống giữa hai khối.
/// - Một cue có mốc thời gian sai (vd `end < start`) chỉ bị bỏ qua kèm `SrtWarning`, không làm mất các cue khác.
/// - Tự lọc thẻ `<i>...</i>`, `{\an8}` và chuẩn hóa mili giây (vd `,5` → `500 ms`).
pub fn parse_srt_with_warnings(input: &str) -> (Vec<SrtCue>, Vec<SrtWarning>) {
    let clean = input.strip_prefix('\u{FEFF}').unwrap_or(input);
    let normalized = clean.replace("\r\n", "\n").replace('\r', "\n");
    let lines: Vec<&str> = normalized.lines().collect();

    // Thu thập chỉ số mọi dòng timing `-->`
    let timing_indices: Vec<usize> = lines
        .iter()
        .enumerate()
        .filter_map(|(idx, line)| looks_like_timing_line(line).then_some(idx))
        .collect();

    let mut cues = Vec::with_capacity(timing_indices.len());
    let mut warnings = Vec::new();
    let mut auto_idx = 0u32;

    for (k, &t_idx) in timing_indices.iter().enumerate() {
        let time_line = lines[t_idx];
        let Some((lhs, rhs)) = time_line.split_once("-->") else {
            continue;
        };

        // Xác định điểm kết thúc của phần chữ thuộc cue hiện tại
        let next_limit = if let Some(&next_t) = timing_indices.get(k + 1) {
            if next_t > t_idx + 1 && is_pure_digits(lines[next_t - 1]) {
                next_t - 1
            } else {
                next_t
            }
        } else {
            lines.len()
        };

        // Parse timestamp
        let start = match parse_srt_timestamp(lhs) {
            Ok(t) => t,
            Err(msg) => {
                warnings.push(SrtWarning { line: t_idx + 1, message: msg });
                continue;
            }
        };
        let rhs_ts = rhs.split_whitespace().next().unwrap_or("");
        let end = match parse_srt_timestamp(rhs_ts) {
            Ok(t) => t,
            Err(msg) => {
                warnings.push(SrtWarning { line: t_idx + 1, message: msg });
                continue;
            }
        };
        if end < start {
            warnings.push(SrtWarning {
                line: t_idx + 1,
                message: format!(
                    "thời điểm kết thúc ({:.3}s) nhỏ hơn bắt đầu ({:.3}s) — bỏ qua cue",
                    end.as_secs_f64(),
                    start.as_secs_f64()
                ),
            });
            continue;
        }

        // Lấy số thứ tự (nếu dòng ngay trước dòng timing là số nguyên dương và không thuộc dòng timing trước)
        let prev_t_opt = k.checked_sub(1).map(|p| timing_indices[p]);
        auto_idx += 1;
        let index = if t_idx > 0
            && prev_t_opt.is_none_or(|pt| t_idx - 1 > pt)
            && is_pure_digits(lines[t_idx - 1])
        {
            lines[t_idx - 1].trim().parse::<u32>().unwrap_or(auto_idx)
        } else {
            auto_idx
        };

        // Gom các dòng chữ trong `(t_idx + 1)..next_limit`, bỏ dòng rỗng / toàn dấu cách
        let raw_text = lines[t_idx + 1..next_limit]
            .iter()
            .map(|l| l.trim())
            .filter(|l| !l.is_empty())
            .collect::<Vec<_>>()
            .join("\n");
        let text = strip_subtitle_tags(&raw_text);
        if text.trim().is_empty() {
            warnings.push(SrtWarning {
                line: t_idx + 1,
                message: "cue không có nội dung chữ sau khi lọc thẻ — bỏ qua".into(),
            });
            continue;
        }

        cues.push(SrtCue { index, start, end, text });
    }

    (cues, warnings)
}

/// Phân tích chuỗi `.srt`, bỏ qua cue lỗi thay vì làm hỏng cả file.
/// Trả `Err(Error::Decode)` chỉ khi file không có cue hợp lệ nào dù có dòng thời gian lỗi.
pub fn parse_srt(input: &str) -> Result<Vec<SrtCue>> {
    let (cues, warnings) = parse_srt_with_warnings(input);
    if cues.is_empty() && !warnings.is_empty() {
        return Err(Error::Decode(format!(
            "không đọc được cue SRT hợp lệ nào (dòng {}: {})",
            warnings[0].line, warnings[0].message
        )));
    }
    Ok(cues)
}

/// Chia một câu SRT thành danh sách `WordTiming` cho karaoke (tỉ lệ theo số ký tự mỗi từ).
pub fn cue_to_words(cue: &SrtCue) -> Vec<WordTiming> {
    let raw_words: Vec<&str> = cue.text.split_whitespace().collect();
    if raw_words.is_empty() {
        return Vec::new();
    }

    let total_us = (cue.end.micros() - cue.start.micros()).max(0);
    let weights: Vec<usize> = raw_words
        .iter()
        .map(|w| w.chars().filter(|c| c.is_alphanumeric()).count().max(1))
        .collect();
    let total_w: usize = weights.iter().sum();

    let mut out = Vec::with_capacity(raw_words.len());
    let mut acc_w = 0usize;
    let mut prev_t = cue.start.micros();

    for (i, (&word, &w)) in raw_words.iter().zip(weights.iter()).enumerate() {
        acc_w += w;
        let next_t = if i + 1 == raw_words.len() {
            cue.end.micros()
        } else {
            cue.start.micros() + ((total_us as i128 * acc_w as i128) / total_w as i128) as i64
        };
        out.push(WordTiming {
            text: word.to_string(),
            start: Time::from_micros(prev_t),
            end: Time::from_micros(next_t.max(prev_t)),
        });
        prev_t = next_t;
    }
    out
}

/// Chuyển danh sách `SrtCue` thành các `TextLayer` karaoke dựa trên một `template` định dạng sẵn.
pub fn srt_to_layers(cues: &[SrtCue], template: &TextLayer) -> Vec<TextLayer> {
    cues.iter()
        .map(|cue| {
            let mut layer = template.clone();
            layer.text = cue.text.clone();
            layer.start = cue.start;
            layer.end = cue.end;
            layer.words = cue_to_words(cue);
            layer
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_vietnamese_srt_and_builds_karaoke_words() {
        let srt = "\u{FEFF}1\r\n00:00:00,000 --> 00:00:04,000\r\nNếu chỉ sau một đêm mưa,\r\ncả gia đình bị thiêu trụi.\r\n\r\n2\r\n00:00:04,500 --> 00:00:06,500\r\nTiếng Việt: ế ộ ử ữ\r\n";
        let cues = parse_srt(srt).unwrap();
        assert_eq!(cues.len(), 2);
        assert_eq!(cues[0].index, 1);
        assert_eq!(cues[0].start, Time::from_secs_f64(0.0));
        assert_eq!(cues[0].end, Time::from_secs_f64(4.0));
        assert!(cues[1].text.contains("ế ộ ử ữ"));

        let words = cue_to_words(&cues[1]);
        assert_eq!(words.len(), 6);
        assert_eq!(words.first().unwrap().start, cues[1].start);
        assert_eq!(words.last().unwrap().end, cues[1].end);
        assert!(words.windows(2).all(|p| p[0].end <= p[1].start));
    }

    #[test]
    fn r2_whitespace_separator_and_missing_blank_line_do_not_merge_cues() {
        // Trường hợp 1: dòng ngăn cách chứa dấu cách "\n   \n"
        // Trường hợp 2: thiếu hẳn dòng trống giữa cue 2 và cue 3
        let srt = "1\n00:00:00,000 --> 00:00:01,000\nCâu một\n   \n2\n00:00:01,000 --> 00:00:02,000\nCâu hai\n3\n00:00:02,000 --> 00:00:03,000\nCâu ba\n";
        let (cues, warnings) = parse_srt_with_warnings(srt);
        assert!(warnings.is_empty(), "{warnings:?}");
        assert_eq!(cues.len(), 3);
        assert_eq!(cues[0].text, "Câu một");
        assert_eq!(cues[1].text, "Câu hai");
        assert_eq!(cues[2].text, "Câu ba");
    }

    #[test]
    fn r2_bad_cue_is_skipped_with_warning_not_failing_whole_file() {
        let srt = "1\n00:00:00,000 --> 00:00:01,000\nỔn đầu\n\n2\n00:00:05,000 --> 00:00:02,000\nCue ngược giờ\n\n3\n00:00:06,000 --> 00:00:08,000\nỔn cuối\n";
        let (cues, warnings) = parse_srt_with_warnings(srt);
        assert_eq!(cues.len(), 2);
        assert_eq!(cues[0].text, "Ổn đầu");
        assert_eq!(cues[1].text, "Ổn cuối");
        assert_eq!(warnings.len(), 1);
        assert_eq!(warnings[0].line, 6);
        assert_eq!(parse_srt(srt).unwrap().len(), 2);
    }

    #[test]
    fn r2_strips_html_and_ass_tags() {
        let srt = "1\n00:00:00,000 --> 00:00:02,000\n{\\an8}<i>Xin chào</i> <font color=\"#FFD700\"><b>Việt Nam</b></font> (a < 5)\n";
        let cues = parse_srt(srt).unwrap();
        assert_eq!(cues.len(), 1);
        assert_eq!(cues[0].text, "Xin chào Việt Nam (a < 5)");
    }

    #[test]
    fn r2_normalizes_short_milliseconds() {
        let srt = "1\n00:00:01,5 --> 00:00:02,05\nNgắn mili giây\n";
        let cues = parse_srt(srt).unwrap();
        assert_eq!(cues.len(), 1);
        assert_eq!(cues[0].start, Time::from_micros(1_500_000));
        assert_eq!(cues[0].end, Time::from_micros(2_050_000));
    }
}
