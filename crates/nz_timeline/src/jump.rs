//! Jump-cut: cắt khoảng lặng của giọng NHƯNG kéo cả hình, chữ và mốc phụ đề đi theo, nên mọi thứ vẫn khớp.
//!
//! Cách làm: giọng đã cắt có độ dài mới; mỗi khung của video cuối ở thời điểm `t'` được dựng bằng chính khung của
//! timeline gốc ở thời điểm `t = to_orig(t')` (nhảy qua các đoạn đã bỏ). Vì hình, hiệu ứng và chữ karaoke đều tính
//! theo thời gian gốc nên chúng tự khớp với tiếng, không phải dịch từng thứ. `retime_srt` xuất thêm bản SRT đã dịch
//! mốc cho ai cần dùng ở nơi khác.

use crate::backend::{BoxSource, FrameError, FrameSource, Rendered};
use crate::spec::{secs_to_us, Timeline};
use nz_core::{Frame, Time};
use nz_recipe::Issue;
use serde::Serialize;

/// Các đoạn đã bỏ (micro giây theo thời gian GỐC), xếp tăng dần và không chồng nhau.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct JumpMap {
    removed: Vec<(i64, i64)>,
}

impl JumpMap {
    pub fn new(removed: impl IntoIterator<Item = (Time, Time)>) -> Self {
        let mut v: Vec<(i64, i64)> = removed.into_iter().map(|(a, b)| (a.micros(), b.micros())).filter(|(a, b)| b > a).collect();
        v.sort_unstable();
        // Gộp các đoạn chạm hoặc chồng nhau để phép đổi thời gian luôn đơn điệu.
        let mut merged: Vec<(i64, i64)> = Vec::with_capacity(v.len());
        for (a, b) in v {
            match merged.last_mut() {
                Some(last) if a <= last.1 => last.1 = last.1.max(b),
                _ => merged.push((a, b)),
            }
        }
        JumpMap { removed: merged }
    }

    pub fn is_empty(&self) -> bool {
        self.removed.is_empty()
    }

    /// Các đoạn đã bỏ, micro giây theo thời gian gốc.
    pub fn removed_us(&self) -> &[(i64, i64)] {
        &self.removed
    }

    /// Thời gian gốc -> thời gian sau khi cắt. Điểm nằm trong đoạn bị bỏ rơi về đầu đoạn đó.
    pub fn to_new(&self, t_us: i64) -> i64 {
        let mut cut = 0;
        for &(a, b) in &self.removed {
            if t_us >= b {
                cut += b - a;
            } else if t_us > a {
                cut += t_us - a;
            } else {
                break;
            }
        }
        t_us - cut
    }

    /// Thời gian sau khi cắt -> thời gian gốc (điểm ngay sau mối cắt ứng với cuối đoạn đã bỏ).
    pub fn to_orig(&self, t_us: i64) -> i64 {
        let mut o = t_us;
        for &(a, b) in &self.removed {
            if o >= a {
                o += b - a;
            } else {
                break;
            }
        }
        o
    }

    /// Độ dài sau khi cắt của một đoạn `[0, len_us)` theo thời gian gốc.
    pub fn new_len(&self, len_us: i64) -> i64 {
        self.to_new(len_us)
    }

    /// Tổng thời lượng bị bỏ trong `[0, len_us)`.
    pub fn removed_within(&self, len_us: i64) -> i64 {
        len_us - self.new_len(len_us)
    }

    /// Cảnh báo khi một đoạn bị cắt rơi vào trong cửa sổ chuyển cảnh (hiệu ứng sẽ bị nhảy một nhịp).
    pub fn transition_warnings(&self, tl: &Timeline) -> Vec<Issue> {
        let slots = tl.slots();
        let mut out = Vec::new();
        for (i, s) in tl.scenes.iter().enumerate() {
            let Some(t) = s.transition_in else { continue };
            let (w0, w1) = (slots[i].start_us, slots[i].start_us + secs_to_us(t.duration));
            if let Some(&(a, b)) = self.removed.iter().find(|&&(a, b)| a < w1 && b > w0) {
                out.push(Issue::warning(
                    format!("scenes[{i}].transition_in"),
                    format!(
                        "đoạn lặng bị cắt ({:.2}s–{:.2}s) nằm trong chuyển cảnh ({:.2}s–{:.2}s): hiệu ứng chuyển cảnh sẽ bị nhảy một nhịp",
                        a as f64 / 1e6,
                        b as f64 / 1e6,
                        w0 as f64 / 1e6,
                        w1 as f64 / 1e6
                    ),
                ));
            }
        }
        out
    }

    /// Dịch lại mốc của một file SRT sang thời gian sau khi cắt. Câu nằm gọn trong đoạn bị bỏ thì bị loại;
    /// câu bị cắt một phần giữ lại phần còn sống. Các câu được đánh số lại từ 1.
    pub fn retime_srt(&self, srt: &str) -> String {
        self.retime_srt_with_warnings(srt).0
    }

    /// Như `retime_srt`, kèm cảnh báo cho các cue lỗi bị bỏ. Đọc bằng CHÍNH bộ đọc SRT của phụ đề hiển thị
    /// (`nz_text::parse_srt_with_warnings`: tách cue theo dòng `-->`, chịu dòng trống chứa dấu cách / thiếu dòng trống,
    /// gỡ thẻ `<i>`/`{\an8}`), nên `srt_out` luôn khớp từng cue với phụ đề vẽ lên video.
    pub fn retime_srt_with_warnings(&self, srt: &str) -> (String, Vec<String>) {
        let (cues, warns) = nz_text::parse_srt_with_warnings(srt);
        let warnings = warns.into_iter().map(|w| format!("SRT dòng {}: {}", w.line, w.message)).collect();
        let mut out: Vec<String> = Vec::new();
        for c in &cues {
            let (na, nb) = (self.to_new(c.start.micros()), self.to_new(c.end.micros()));
            if nb <= na {
                continue; // cả câu nằm trong đoạn đã bỏ
            }
            out.push(format!("{}\n{} --> {}\n{}\n", out.len() + 1, fmt_ts(na), fmt_ts(nb), c.text));
        }
        (out.join("\n"), warnings)
    }
}

fn fmt_ts(us: i64) -> String {
    let ms = (us.max(0) + 500) / 1000;
    format!("{:02}:{:02}:{:02},{:03}", ms / 3_600_000, ms / 60_000 % 60, ms / 1000 % 60, ms % 1000)
}

/// Khung ở thời điểm `t'` của video cuối = khung của timeline gốc ở `to_orig(t')`.
pub struct RetimedSource<'a> {
    inner: BoxSource<'a>,
    map: JumpMap,
}

impl<'a> RetimedSource<'a> {
    pub fn new(inner: BoxSource<'a>, map: JumpMap) -> Self {
        RetimedSource { inner, map }
    }
}

impl FrameSource for RetimedSource<'_> {
    fn render_at(&mut self, t: Time, index: u64) -> Result<Frame, FrameError> {
        let mut f = self.inner.render_at(Time::from_micros(self.map.to_orig(t.micros())), index)?;
        f.pts = t;
        Ok(f)
    }

    fn render_native(&mut self, t: Time, index: u64) -> Result<Rendered, FrameError> {
        let mut r = self.inner.render_native(Time::from_micros(self.map.to_orig(t.micros())), index)?;
        match &mut r {
            Rendered::Cpu(f) => f.pts = t,
            Rendered::Gpu(g) => g.pts = t,
        }
        Ok(r)
    }

    fn warnings(&self) -> &[Issue] {
        self.inner.warnings()
    }

    fn backend_name(&self) -> &'static str {
        self.inner.backend_name()
    }

    fn drain_runtime_warnings(&mut self) -> Vec<Issue> {
        self.inner.drain_runtime_warnings()
    }

    fn adapter_name(&self) -> Option<String> {
        self.inner.adapter_name()
    }
}

#[derive(Clone, Debug, Serialize)]
pub struct JumpCutReport {
    /// Các đoạn đã bỏ `[bắt đầu, kết thúc]`, giây theo thời gian gốc.
    pub removed: Vec<[f64; 2]>,
    pub removed_s: f64,
    /// Độ dài phần hình trước và sau khi cắt (giây).
    pub original_s: f64,
    pub final_s: f64,
    /// File SRT đã dịch mốc (nếu yêu cầu `srt_out` và đã ghi).
    pub srt_out: Option<String>,
}

impl JumpCutReport {
    pub fn new(map: &JumpMap, visual_us: i64, srt_out: Option<String>) -> Self {
        let removed: Vec<[f64; 2]> = map.removed_us().iter().map(|&(a, b)| [a as f64 / 1e6, b as f64 / 1e6]).collect();
        JumpCutReport {
            removed,
            removed_s: map.removed_within(visual_us) as f64 / 1e6,
            original_s: visual_us as f64 / 1e6,
            final_s: map.new_len(visual_us) as f64 / 1e6,
            srt_out,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn t(s: f64) -> Time {
        Time::from_secs_f64(s)
    }

    fn map() -> JumpMap {
        // bỏ [1,2) và [5,5.5)
        JumpMap::new([(t(5.0), t(5.5)), (t(1.0), t(2.0))])
    }

    #[test]
    fn new_sorts_and_merges() {
        let m = JumpMap::new([(t(3.0), t(4.0)), (t(1.0), t(3.0)), (t(8.0), t(8.0)), (t(0.5), t(0.7))]);
        assert_eq!(m.removed_us(), &[(500_000, 700_000), (1_000_000, 4_000_000)]);
    }

    #[test]
    fn to_new_and_to_orig_are_consistent() {
        let m = map();
        assert_eq!(m.to_new(0), 0);
        assert_eq!(m.to_new(1_000_000), 1_000_000);
        assert_eq!(m.to_new(1_500_000), 1_000_000, "trong đoạn bỏ rơi về đầu đoạn");
        assert_eq!(m.to_new(2_000_000), 1_000_000);
        assert_eq!(m.to_new(4_000_000), 3_000_000);
        assert_eq!(m.to_new(6_000_000), 4_500_000);
        assert_eq!(m.to_orig(500_000), 500_000);
        assert_eq!(m.to_orig(1_000_000), 2_000_000, "ngay sau mối cắt = cuối đoạn bỏ");
        assert_eq!(m.to_orig(3_000_000), 4_000_000);
        assert_eq!(m.to_orig(4_000_000), 5_500_000);
        // Mọi thời điểm không nằm trong [a, b) của một đoạn bỏ thì to_orig(to_new(t)) == t.
        for us in (0..8_000_000).step_by(10_000) {
            if !m.removed_us().iter().any(|&(a, b)| us >= a && us < b) {
                assert_eq!(m.to_orig(m.to_new(us)), us, "{us}");
            }
        }
        assert_eq!(m.new_len(10_000_000), 8_500_000);
        assert_eq!(m.removed_within(10_000_000), 1_500_000);
        assert_eq!(m.removed_within(5_200_000), 1_200_000, "đoạn cuối chỉ tính phần nằm trong [0,len)");
    }

    #[test]
    fn empty_map_is_identity() {
        let m = JumpMap::default();
        assert!(m.is_empty());
        assert_eq!((m.to_new(123), m.to_orig(123), m.new_len(999)), (123, 123, 999));
    }

    #[test]
    fn retime_srt_shifts_trims_and_renumbers() {
        let srt = "1\n00:00:00,500 --> 00:00:00,900\nmột\n\n2\n00:00:01,200 --> 00:00:01,800\nnằm trong đoạn bỏ\n\n3\n00:00:01,500 --> 00:00:03,000\nbị cắt đầu\ntwo lines\n\n4\n00:00:05,000 --> 00:00:06,000\nvắt qua đoạn bỏ thứ hai\n\n5\n00:00:07.250 --> 00:00:08.000\ndấu chấm\n";
        let out = map().retime_srt(srt);
        let want = "1\n00:00:00,500 --> 00:00:00,900\nmột\n\n2\n00:00:01,000 --> 00:00:02,000\nbị cắt đầu\ntwo lines\n\n3\n00:00:04,000 --> 00:00:04,500\nvắt qua đoạn bỏ thứ hai\n\n4\n00:00:05,750 --> 00:00:06,500\ndấu chấm\n";
        assert_eq!(out, want);
        // Kết quả đọc lại được bằng bộ đọc SRT của dự án và đúng mốc.
        let cues = nz_text::parse_srt(&out).unwrap();
        assert_eq!(cues.len(), 4);
        assert_eq!(cues[1].start, t(1.0));
    }

    #[test]
    fn retime_srt_khong_mat_cue_khi_dong_trong_co_dau_cach_hoac_thieu_dong_trong() {
        // Hai lỗi định dạng hay gặp: dòng "trống" chứa dấu cách, và hai cue dính liền không có dòng trống.
        let srt = "1\n00:00:00,500 --> 00:00:00,900\nmột\n   \n2\n00:00:01,200 --> 00:00:01,800\nhai\n3\n00:00:07,250 --> 00:00:08,000\nba\n";
        let (out, warns) = map().retime_srt_with_warnings(srt);
        assert!(warns.is_empty(), "{warns:?}");
        let cues = nz_text::parse_srt(&out).unwrap();
        // cue 2 (1,2-1,8 s) nằm trong đoạn bỏ; cue 1 và 3 còn.
        assert_eq!(cues.iter().map(|c| c.text.as_str()).collect::<Vec<_>>(), ["một", "ba"]);
    }

    #[test]
    fn retime_srt_khong_panic_voi_ky_tu_la_va_bao_cue_loi() {
        let srt = "1\n00:00:01,12345é --> 00:00:02,000\nlỗi mốc\n\n2\n00:00:00,500 --> 00:00:00,900\ntốt\n";
        let (out, warns) = map().retime_srt_with_warnings(srt);
        assert_eq!(warns.len(), 1, "{warns:?}");
        assert!(out.contains("tốt") && !out.contains("lỗi mốc"));
    }

    #[test]
    fn retime_srt_with_crlf_bom_and_no_cuts_keeps_times() {
        let srt = "\u{feff}1\r\n00:00:01,000 --> 00:00:02,000\r\nxin chào\r\n";
        assert_eq!(JumpMap::default().retime_srt(srt), "1\n00:00:01,000 --> 00:00:02,000\nxin chào\n");
    }

    #[test]
    fn timestamp_helpers() {
        assert_eq!(fmt_ts(3_723_456_000), "01:02:03,456");
    }
}
