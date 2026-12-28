use super::*;
use nz_audio::{write_wav, WavFormat};
use nz_core::{Filter, Frame, Rgba, SAMPLE_RATE};
use std::cell::RefCell;
use std::rc::Rc;

struct TempDir(PathBuf);

impl TempDir {
    fn new(tag: &str) -> Self {
        let d = std::env::temp_dir().join(format!("nz_timeline_{tag}_{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        TempDir(d)
    }
    fn png(&self, name: &str, c: Rgba) {
        nz_image::save_png(&Frame::filled(64, 48, c).unwrap(), self.0.join(name)).unwrap();
    }
    /// Giọng giả gồm các đoạn `(giây, có_tiếng)`: có tiếng = sin 300 Hz, không = im lặng tuyệt đối.
    fn wav_pattern(&self, name: &str, segs: &[(f32, bool)]) {
        let mut mono: Vec<f32> = Vec::new();
        for &(secs, voiced) in segs {
            let n = (SAMPLE_RATE as f32 * secs).round() as usize;
            let start = mono.len();
            mono.extend((0..n).map(|i| if voiced { 0.2 * (2.0 * std::f32::consts::PI * 300.0 * (start + i) as f32 / SAMPLE_RATE as f32).sin() } else { 0.0 }));
        }
        write_wav(self.0.join(name), &AudioBuffer::from_mono(&mono), WavFormat::Float32).unwrap();
    }
    fn wav(&self, name: &str, secs: f32) {
        let n = (SAMPLE_RATE as f32 * secs) as usize;
        let mono: Vec<f32> = (0..n).map(|i| 0.2 * (2.0 * std::f32::consts::PI * 300.0 * i as f32 / SAMPLE_RATE as f32).sin()).collect();
        write_wav(self.0.join(name), &AudioBuffer::from_mono(&mono), WavFormat::Float32).unwrap();
    }
}

impl Drop for TempDir {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

#[derive(Default)]
struct Sink {
    frames: Vec<Frame>,
    audio_frames: usize,
    finished: bool,
}

struct Mock(Rc<RefCell<Sink>>);

impl VideoWriter for Mock {
    fn write_frame(&mut self, f: &Frame) -> nz_core::Result<()> {
        self.0.borrow_mut().frames.push(f.clone());
        Ok(())
    }
    fn write_audio(&mut self, a: &AudioBuffer) -> nz_core::Result<()> {
        self.0.borrow_mut().audio_frames += a.frames();
        Ok(())
    }
    fn finish(self: Box<Self>) -> nz_core::Result<()> {
        self.0.borrow_mut().finished = true;
        Ok(())
    }
}

const RED: Rgba = Rgba { r: 200, g: 30, b: 30, a: 255 };
const BLUE: Rgba = Rgba { r: 30, g: 30, b: 200, a: 255 };

fn reg() -> Registry {
    Registry::builtin()
}

fn render(tl: &Timeline, base: &Path) -> (Report, Rc<RefCell<Sink>>) {
    let sink = Rc::new(RefCell::new(Sink::default()));
    let rep = render_video(tl, base, &reg(), Box::new(Mock(sink.clone())), &mut |_, _| {}).unwrap();
    (rep, sink)
}

fn two_scenes(extra: &str) -> String {
    format!(
        r#"{{ "video": {{ "width": 64, "height": 48, "fps": 10 }},
             {extra}
             "scenes": [ {{ "image": "a.png", "duration": 1.0 }},
                         {{ "image": "b.png", "duration": 1.0, "transition_in": {{ "type": "fade", "duration": 0.4 }} }} ] }}"#
    )
}

fn px(f: &Frame) -> Rgba {
    f.pixel(32, 24).unwrap()
}

#[test]
fn parse_reports_every_problem_with_paths_and_hints() {
    let text = r##"{
        "sceens": [],
        "video": { "width": 65, "height": 48, "fpss": 30 },
        "audio": { "voice": "v.wav", "pipeline": [ { "op": "audio_trim_silence" }, { "op": "audio_voice_polish", "trim_silence": true } ] },
        "scenes": [
          { "image": "a.png", "duratoin": 2 },
          { "image": "a.png", "duration": 2, "effects": [ { "op": "vigentte" }, { "op": "vignette", "strength": 3 } ],
            "transition_in": { "type": "fde", "duration": 5 } },
          { "image": "a.png", "video": "b.mp4", "duration": 1 }
        ],
        "captions": { "font": "Arial" }
    }"##;
    let errs: Vec<Issue> = parse(text, &reg()).unwrap_err().into_iter().filter(Issue::is_error).collect();
    let has = |path: &str, needle: &str| errs.iter().any(|i| i.path == path && i.message.contains(needle));
    assert!(has("sceens", "scenes"), "{errs:#?}");
    assert!(has("video", "chẵn"), "{errs:#?}");
    assert!(has("video.fpss", "fps"), "{errs:#?}");
    assert!(has("audio.pipeline[0].op", "lệch"), "{errs:#?}");
    assert!(has("audio.pipeline[1].trim_silence", "lệch"), "{errs:#?}");
    assert!(has("scenes[0].duratoin", "duration"), "{errs:#?}");
    assert!(has("scenes[1].effects[0].op", "vignette"), "{errs:#?}");
    assert!(has("scenes[1].effects[1].strength", "ngoài khoảng"), "{errs:#?}");
    assert!(has("scenes[1].transition_in.type", "fade"), "{errs:#?}");
    assert!(has("scenes[2]", "HOẶC"), "{errs:#?}");
    assert!(has("captions.srt", "thiếu"), "{errs:#?}");
}

#[test]
fn trim_silence_is_forced_off_for_voice_polish() {
    let text = r#"{ "audio": { "voice": "v.wav", "pipeline": [ { "op": "audio_voice_polish" } ] },
                    "scenes": [ { "image": "a.png", "duration": 1 } ] }"#;
    let (tl, _) = parse(text, &reg()).unwrap();
    let step = &tl.audio.unwrap().pipeline[0];
    assert_eq!(step.params.get("trim_silence"), Some(&serde_json::Value::Bool(false)));
}

#[test]
fn transitions_overlap_scenes_on_the_timeline() {
    let (tl, _) = parse(&two_scenes(""), &reg()).unwrap();
    let s = tl.slots();
    assert_eq!((s[0].start_us, s[0].end_us), (0, 1_000_000));
    assert_eq!((s[1].start_us, s[1].end_us), (600_000, 1_600_000));
    assert_eq!(tl.visual_duration_us(), 1_600_000);
}

#[test]
fn first_scene_cannot_have_a_transition_and_chain_must_fit() {
    let bad = r#"{ "scenes": [ { "image": "a.png", "duration": 2, "transition_in": { "type": "fade" } } ] }"#;
    let e = parse(bad, &reg()).unwrap_err();
    assert!(e.iter().any(|i| i.path == "scenes[0].transition_in"));

    let tight = r#"{ "scenes": [ { "image": "a.png", "duration": 2 },
        { "image": "a.png", "duration": 1, "transition_in": { "type": "fade", "duration": 0.7 } },
        { "image": "a.png", "duration": 2, "transition_in": { "type": "fade", "duration": 0.7 } } ] }"#;
    let e = parse(tight, &reg()).unwrap_err();
    assert!(e.iter().any(|i| i.path == "scenes[1].duration" && i.message.contains("không đủ")), "{e:#?}");

    let long = r#"{ "scenes": [ { "image": "a.png", "duration": 2 }, { "image": "a.png", "duration": 3, "transition_in": { "type": "fade", "duration": 2.5 } } ] }"#;
    let e = parse(long, &reg()).unwrap_err();
    assert!(e.iter().any(|i| i.path == "scenes[1].transition_in.duration" && i.message.contains("ngắn hơn")), "{e:#?}");
}

#[test]
fn renders_scenes_transition_and_syncs_audio() {
    let d = TempDir::new("render");
    d.png("a.png", RED);
    d.png("b.png", BLUE);
    d.wav("v.wav", 1.0);
    let (tl, _) = load(&two_scenes(r#""audio": { "voice": "v.wav" },"#), &d.0, &reg()).unwrap();
    let (rep, sink) = render(&tl, &d.0);
    let s = sink.borrow();

    assert!(s.finished);
    assert_eq!(rep.frames, 16); // 1.6 s * 10 fps
    assert_eq!(s.frames.len(), 16);
    assert!(s.frames.windows(2).all(|w| w[0].pts < w[1].pts), "pts phải tăng dần");
    assert_eq!(px(&s.frames[0]), RED);
    assert_eq!(px(&s.frames[15]), BLUE);
    // Giữa chuyển cảnh (t = 0.8 s → khung 8): pha trộn, không còn đỏ thuần hay xanh thuần.
    let mid = px(&s.frames[8]);
    assert!(mid.r > 40 && mid.r < 190 && mid.b > 40 && mid.b < 190, "{mid:?}");
    // Giọng 1 s ngắn hơn hình 1.6 s: âm thanh được đệm im lặng cho đủ.
    assert_eq!(s.audio_frames, SAMPLE_RATE as usize * 16 / 10);
    assert!((rep.duration_s - 1.6).abs() < 0.11);
    assert!(rep.audio.is_some());
}

fn render_with(tl: &Timeline, base: &Path, opts: &RenderOptions) -> Result<(Report, Rc<RefCell<Sink>>), RecipeError> {
    let sink = Rc::new(RefCell::new(Sink::default()));
    let rep = render_video_with(tl, base, &reg(), Box::new(Mock(sink.clone())), opts, &mut |_, _| {})?;
    Ok((rep, sink))
}

#[test]
fn backend_cpu_va_auto_ra_cung_khung_hinh_voi_ham_cu() {
    let d = TempDir::new("backend_cpu");
    d.png("a.png", RED);
    d.png("b.png", BLUE);
    let (tl, _) = load(&two_scenes(""), &d.0, &reg()).unwrap();
    let (rep0, old) = render(&tl, &d.0);
    for backend in [Backend::Cpu, Backend::Auto] {
        let (rep, new) = render_with(&tl, &d.0, &RenderOptions { backend, gpu: None }).unwrap();
        assert_eq!(rep.backend, "cpu", "{backend:?}");
        assert_eq!(rep.frames, rep0.frames);
        let (o, n) = (old.borrow(), new.borrow());
        assert_eq!(o.frames.len(), n.frames.len());
        assert!(o.frames.iter().zip(&n.frames).all(|(a, b)| a.pts == b.pts && a.data() == b.data()), "{backend:?}: khung phải giống hệt");
    }
}

#[test]
fn backend_gpu_bao_loi_ro_rang_va_khong_ghi_khung() {
    // Adapter số 99 không có trên máy nào: lỗi xác định, không phụ thuộc máy có GPU hay không.
    let d = TempDir::new("backend_gpu");
    d.png("a.png", RED);
    d.png("b.png", BLUE);
    let (tl, _) = load(&two_scenes(""), &d.0, &reg()).unwrap();
    let opts = RenderOptions { backend: Backend::Gpu, gpu: Some(99) };
    let err = render_with(&tl, &d.0, &opts).err().expect("--backend gpu --gpu 99 phải lỗi");
    let msg = err.to_string();
    assert!(msg.contains("GPU"), "{msg}");
    assert!(dry_run_with(&tl, &d.0, &reg(), &opts).is_err());
    let png = d.0.join("p.png");
    assert!(preview_with(&tl, &d.0, 0.0, &png, &opts).is_err());
    assert!(!png.exists(), "lỗi backend không được để lại file");
}

/// Nguồn khung giả "GPU": dựng bằng CPU nhưng tự báo lỗi từ khung `fail_at` (mô phỏng TDR / driver reset).
struct FaultySource {
    inner: Renderer,
    fail_at: u64,
    error: fn() -> FrameError,
}

impl FaultySource {
    fn lost(inner: Renderer, fail_at: u64) -> Self {
        FaultySource { inner, fail_at, error: || FrameError::DeviceLost("DXGI_ERROR_DEVICE_REMOVED (giả lập)".into()) }
    }
}

impl FrameSource for FaultySource {
    fn render_at(&mut self, t: Time, index: u64) -> Result<Frame, FrameError> {
        if index >= self.fail_at {
            return Err((self.error)());
        }
        FrameSource::render_at(&mut self.inner, t, index)
    }
    fn warnings(&self) -> &[Issue] {
        FrameSource::warnings(&self.inner)
    }
    fn backend_name(&self) -> &'static str {
        "gpu"
    }
}

fn render_core<'a>(tl: &'a Timeline, base: &Path, make: &(dyn Fn() -> Result<BoxSource<'a>, RecipeError> + Sync + 'a)) -> Result<(Report, Rc<RefCell<Sink>>), RecipeError> {
    let sink = Rc::new(RefCell::new(Sink::default()));
    let rep = render_video_core(tl, base, &reg(), Box::new(Mock(sink.clone())), &|_| make(), &mut |_, _| {})?;
    Ok((rep, sink))
}

#[test]
fn gpu_mat_giua_chung_lui_ve_cpu_dung_khung_dang_dung() {
    let d = TempDir::new("fault_mid");
    d.png("a.png", RED);
    d.png("b.png", BLUE);
    d.wav("v.wav", 1.0);
    let (tl, _) = load(&two_scenes(r#""audio": { "voice": "v.wav" },"#), &d.0, &reg()).unwrap();
    let (ref_rep, reference) = render(&tl, &d.0); // chuẩn: CPU thuần

    for fail_at in [0u64, 7, 15] {
        let make = || -> Result<BoxSource<'_>, RecipeError> {
            let primary: BoxSource<'_> = Box::new(FaultySource::lost(Renderer::new(&tl, &d.0)?, fail_at));
            Ok(Box::new(FallbackSource::new(primary, || Ok(Box::new(Renderer::new(&tl, &d.0)?) as BoxSource<'_>))))
        };
        let (rep, got) = render_core(&tl, &d.0, &make).unwrap_or_else(|e| panic!("fail_at={fail_at}: {e}"));
        let (a, b) = (reference.borrow(), got.borrow());

        assert!(b.finished, "fail_at={fail_at}");
        assert_eq!(rep.frames, ref_rep.frames);
        assert_eq!(b.frames.len(), a.frames.len(), "không được thiếu/thừa khung (fail_at={fail_at})");
        assert!(b.frames.windows(2).all(|w| w[0].pts < w[1].pts), "pts phải tăng đơn điệu (fail_at={fail_at})");
        assert!(a.frames.iter().zip(&b.frames).all(|(x, y)| x.pts == y.pts && x.data() == y.data()), "khung phải giống chuẩn CPU (fail_at={fail_at})");
        assert_eq!(b.audio_frames, a.audio_frames, "A/V phải khớp (fail_at={fail_at})");
        assert_eq!(rep.backend, "cpu", "fail_at={fail_at}");
        let w: Vec<_> = rep.warnings.iter().filter(|w| w.message.contains("chuyển sang CPU")).collect();
        assert_eq!(w.len(), 1, "đúng một cảnh báo lùi (fail_at={fail_at}): {:?}", rep.warnings);
        assert!(w[0].message.contains(&format!("khung {fail_at}")) && w[0].message.contains("DEVICE_REMOVED"), "{}", w[0].message);
    }
}

#[test]
fn gpu_khong_hong_thi_khong_co_canh_bao_lui() {
    let d = TempDir::new("fault_none");
    d.png("a.png", RED);
    d.png("b.png", BLUE);
    let (tl, _) = load(&two_scenes(""), &d.0, &reg()).unwrap();
    let make = || -> Result<BoxSource<'_>, RecipeError> {
        let primary: BoxSource<'_> = Box::new(FaultySource::lost(Renderer::new(&tl, &d.0)?, u64::MAX));
        Ok(Box::new(FallbackSource::new(primary, || Ok(Box::new(Renderer::new(&tl, &d.0)?) as BoxSource<'_>))))
    };
    let (rep, _) = render_core(&tl, &d.0, &make).unwrap();
    assert_eq!(rep.backend, "gpu");
    assert!(rep.warnings.iter().all(|w| !w.message.contains("chuyển sang CPU")), "{:?}", rep.warnings);
}

#[test]
fn loi_khac_khong_bi_che_boi_duong_lui_va_mat_thiet_bi_lan_hai_la_loi() {
    let d = TempDir::new("fault_other");
    d.png("a.png", RED);
    d.png("b.png", BLUE);
    let (tl, _) = load(&two_scenes(""), &d.0, &reg()).unwrap();

    // Lỗi không phải DeviceLost (vd shader hỏng): không lùi âm thầm, báo lỗi.
    let make = || -> Result<BoxSource<'_>, RecipeError> {
        let mut f = FaultySource::lost(Renderer::new(&tl, &d.0)?, 3);
        f.error = || FrameError::Other(nz_core::Error::Other("shader transform biên dịch lỗi".into()));
        let primary: BoxSource<'_> = Box::new(f);
        Ok(Box::new(FallbackSource::new(primary, || Ok(Box::new(Renderer::new(&tl, &d.0)?) as BoxSource<'_>))))
    };
    let e = render_core(&tl, &d.0, &make).err().expect("phải lỗi");
    assert!(e.to_string().contains("shader transform"), "{e}");

    // Mất thiết bị rồi nguồn lùi cũng mất thiết bị: không còn đường lùi, báo lỗi rõ ràng (không treo, không im lặng).
    let make = || -> Result<BoxSource<'_>, RecipeError> {
        let primary: BoxSource<'_> = Box::new(FaultySource::lost(Renderer::new(&tl, &d.0)?, 2));
        Ok(Box::new(FallbackSource::new(primary, || Ok(Box::new(FaultySource::lost(Renderer::new(&tl, &d.0)?, 0)) as BoxSource<'_>))))
    };
    let e = render_core(&tl, &d.0, &make).err().expect("phải lỗi");
    assert!(e.to_string().contains("GPU"), "{e}");

    // Không tạo được nguồn CPU để lùi: lỗi nêu cả hai nguyên nhân.
    let make = || -> Result<BoxSource<'_>, RecipeError> {
        let primary: BoxSource<'_> = Box::new(FaultySource::lost(Renderer::new(&tl, &d.0)?, 1));
        Ok(Box::new(FallbackSource::new(primary, || Err(RecipeError::Exec(nz_core::Error::Other("hết bộ nhớ".into()))))))
    };
    let e = render_core(&tl, &d.0, &make).err().expect("phải lỗi");
    let m = e.to_string();
    assert!(m.contains("GPU") && m.contains("hết bộ nhớ"), "{m}");
}

/// Có GPU D3D11 dùng được trên máy này không (test GPU thật tự bỏ qua khi không có).
fn gpu_available() -> bool {
    match crate::gpu::open_context(None) {
        Ok(_) => true,
        Err(e) => {
            eprintln!("[bỏ qua test GPU] {e}");
            false
        }
    }
}

#[test]
fn backend_gpu_that_ra_khung_giong_het_cpu_va_bao_adapter() {
    if !gpu_available() {
        return;
    }
    let d = TempDir::new("gpu_real");
    d.png("a.png", RED);
    d.png("b.png", BLUE);
    d.wav("v.wav", 1.0);
    let (tl, _) = load(&two_scenes(r#""audio": { "voice": "v.wav" },"#), &d.0, &reg()).unwrap();
    let (cpu_rep, cpu) = render(&tl, &d.0);
    let (rep, gpu) = render_with(&tl, &d.0, &RenderOptions { backend: Backend::Gpu, gpu: None }).unwrap();
    assert_eq!(rep.backend, "gpu");
    assert!(rep.adapter.as_deref().is_some_and(|a| !a.is_empty()), "báo cáo phải nêu adapter: {:?}", rep.adapter);
    assert!(rep.warnings.iter().all(|w| !w.message.contains("chưa có kernel")), "{:?}", rep.warnings);
    assert_eq!(rep.frames, cpu_rep.frames);
    let (a, b) = (cpu.borrow(), gpu.borrow());
    assert_eq!(a.frames.len(), b.frames.len());
    for (i, (x, y)) in a.frames.iter().zip(&b.frames).enumerate() {
        assert_eq!(x.pts, y.pts, "khung {i}");
        let diff = nz_core::compare(x, y).unwrap();
        assert!(diff.within(2), "khung {i} lệch so với CPU: {diff:?}");
    }
    assert_eq!(b.audio_frames, a.audio_frames);
}

#[test]
fn auto_chi_chon_gpu_cho_khung_du_lon() {
    let d = TempDir::new("auto_cpu");
    d.png("a.png", RED);
    d.png("b.png", BLUE);
    // Khung nhỏ: luôn CPU.
    let (tl, _) = load(&two_scenes(""), &d.0, &reg()).unwrap();
    assert!(!crate::backend::auto_prefers_gpu(&tl));
    assert_eq!(dry_run(&tl, &d.0, &reg()).unwrap().backend, "cpu");
    let (rep, _) = render_with(&tl, &d.0, &RenderOptions::default()).unwrap();
    assert_eq!((rep.backend.as_str(), rep.adapter), ("cpu", None));
    // Từ 1 MP trở lên: auto muốn GPU (có GPU thật thì dùng, không thì CPU).
    let big = r#"{ "video": { "width": 1080, "height": 1920, "fps": 30 }, "scenes": [ { "image": "a.png", "duration": 1 } ] }"#;
    let (tl, _) = parse(big, &reg()).unwrap();
    assert!(crate::backend::auto_prefers_gpu(&tl));
}

#[test]
fn dry_run_va_preview_ghi_ten_backend() {
    let d = TempDir::new("backend_dry");
    d.png("a.png", RED);
    d.png("b.png", BLUE);
    let (tl, _) = load(&two_scenes(""), &d.0, &reg()).unwrap();
    assert_eq!(dry_run(&tl, &d.0, &reg()).unwrap().backend, "cpu");
    let png = d.0.join("p.png");
    preview(&tl, &d.0, 0.0, &png).unwrap();
    assert!(png.is_file());
}

#[test]
fn audio_longer_than_video_holds_the_last_frame() {
    let d = TempDir::new("hold");
    d.png("a.png", RED);
    d.wav("v.wav", 2.0);
    let text = r#"{ "video": { "width": 64, "height": 48, "fps": 10 }, "audio": { "voice": "v.wav" },
                    "scenes": [ { "image": "a.png", "duration": 1.0 } ] }"#;
    let (tl, _) = load(text, &d.0, &reg()).unwrap();
    let (rep, sink) = render(&tl, &d.0);
    let s = sink.borrow();
    assert_eq!(rep.frames, 20);
    assert_eq!(px(&s.frames[19]), RED);
    assert_eq!(s.audio_frames, SAMPLE_RATE as usize * 2);
}

#[test]
fn cover_and_contain_both_fill_the_canvas() {
    let d = TempDir::new("fit");
    d.png("a.png", RED); // 64x48 (4:3) vào khung dọc 48x64
    for fit in ["cover", "contain"] {
        let text = format!(
            r##"{{ "video": {{ "width": 48, "height": 64, "fps": 10, "background": "#00ff00" }},
                  "scenes": [ {{ "image": "a.png", "duration": 0.5, "fit": "{fit}" }} ] }}"##
        );
        let (tl, _) = load(&text, &d.0, &reg()).unwrap();
        let (_, sink) = render(&tl, &d.0);
        let f = &sink.borrow().frames[0];
        assert_eq!((f.width(), f.height()), (48, 64), "{fit}");
        if fit == "contain" {
            assert_eq!(f.pixel(24, 2).unwrap().g, 255, "phần thừa phải là nền xanh lá");
        } else {
            assert_eq!(f.pixel(24, 2).unwrap(), RED, "cover phải phủ kín");
        }
    }
}

#[test]
fn captions_are_drawn_only_while_active() {
    let d = TempDir::new("cap");
    d.png("a.png", Rgba::new(10, 10, 10, 255));
    std::fs::write(d.0.join("c.srt"), "1\n00:00:00,000 --> 00:00:00,500\nXin chào Việt Nam\n\n").unwrap();
    let text = r#"{ "video": { "width": 320, "height": 240, "fps": 10 },
                    "captions": { "srt": "c.srt", "size_px": 40 },
                    "scenes": [ { "image": "a.png", "duration": 1.0 } ] }"#;
    let (tl, _) = load(text, &d.0, &reg()).unwrap();
    let (_, sink) = render(&tl, &d.0);
    let s = sink.borrow();
    let bright = |f: &Frame| f.data().as_chunks::<4>().0.iter().filter(|p| p[0] > 200).count();
    assert!(bright(&s.frames[2]) > 50, "chữ phải hiện trong 0..0.5 s");
    assert_eq!(bright(&s.frames[8]), 0, "hết câu thì chữ phải biến mất");
}

#[test]
fn captions_x_and_anchor_place_the_text_block() {
    let d = TempDir::new("capxy");
    d.png("a.png", Rgba::new(10, 10, 10, 255));
    std::fs::write(d.0.join("c.srt"), "1\n00:00:00,000 --> 00:00:00,900\nXin chào\n\n").unwrap();
    // Tâm khối chữ (anchor = center) đặt ở 25% ngang, 40% dọc; đáy-giữa (mặc định) thì chữ nằm TRÊN điểm y.
    let centroid = |caps: &str| -> (f32, f32) {
        let text = format!(
            r#"{{ "video": {{ "width": 400, "height": 300, "fps": 10 }},
                 "captions": {{ "srt": "c.srt", "size_px": 40, {caps} }},
                 "scenes": [ {{ "image": "a.png", "duration": 1.0 }} ] }}"#
        );
        let (tl, _) = load(&text, &d.0, &reg()).unwrap();
        let (_, sink) = render(&tl, &d.0);
        let s = sink.borrow();
        let f = &s.frames[2];
        let (mut sx, mut sy, mut n) = (0.0f64, 0.0f64, 0.0f64);
        for y in 0..f.height() {
            for x in 0..f.width() {
                if f.pixel(x, y).unwrap().r > 200 {
                    sx += x as f64;
                    sy += y as f64;
                    n += 1.0;
                }
            }
        }
        assert!(n > 50.0, "chữ phải hiện");
        ((sx / n) as f32, (sy / n) as f32)
    };
    let (cx, cy) = centroid(r#""x": 0.25, "y": 0.4, "anchor": "center""#);
    assert!((cx - 100.0).abs() < 12.0, "tâm ngang {cx} phải ≈ 100 (25% của 400)");
    assert!((cy - 120.0).abs() < 12.0, "tâm dọc {cy} phải ≈ 120 (40% của 300)");
    let (_, by) = centroid(r#""y": 0.4"#);
    assert!(by < 120.0 - 5.0, "anchor mặc định (bottom): chữ phải nằm phía trên y=40%, nhận {by}");

    let e = load(
        r#"{ "captions": { "srt": "c.srt", "anchor": "left" }, "scenes": [ { "image": "a.png", "duration": 1 } ] }"#,
        &d.0,
        &reg(),
    )
    .unwrap_err();
    assert!(e.iter().any(|i| i.path == "captions.anchor"), "{e:#?}");
}

#[test]
fn check_files_names_missing_and_wrong_files() {
    let d = TempDir::new("files");
    let text = r#"{ "output": "x.avi", "audio": { "voice": "none.mp3" },
                    "scenes": [ { "image": "missing.png", "duration": 1 }, { "image": "doc.txt", "duration": 1 } ] }"#;
    let e = load(text, &d.0, &reg()).unwrap_err();
    let has = |p: &str, n: &str| e.iter().any(|i| i.path == p && i.message.contains(n));
    assert!(has("scenes[0].image", "không tìm thấy"), "{e:#?}");
    assert!(has("scenes[1].image", "chỉ nhận"), "{e:#?}");
    assert!(has("audio.voice", "không tìm thấy"), "{e:#?}");
    assert!(has("output", ".mp4"), "{e:#?}");
}

#[test]
fn dry_run_probes_without_writing_and_preview_saves_png() {
    let d = TempDir::new("dry");
    d.png("a.png", RED);
    d.png("b.png", BLUE);
    d.wav("v.wav", 1.0);
    let text = two_scenes(r#""output": "o.mp4", "audio": { "voice": "v.wav" },"#);
    std::fs::write(d.0.join("t.json"), &text).unwrap();

    let rep = run_file(d.0.join("t.json"), &reg(), false, &mut |_, _| {}).unwrap();
    assert!(!rep.wrote);
    assert!(rep.probed_frames >= 4 && rep.estimated_render_s > 0.0);
    assert_eq!(rep.frames, 16);
    assert!(!d.0.join("o.mp4").exists());

    let out = d.0.join("p.png");
    let pr = preview_file(d.0.join("t.json"), &reg(), 0.2, &out).unwrap();
    assert_eq!((pr.width, pr.height), (64, 48));
    assert_eq!(px(&nz_image::load_image(&out).unwrap()), RED);
}

#[test]
fn recognises_timeline_json() {
    assert!(is_timeline_json(r#"{ "scenes": [] }"#));
    assert!(is_timeline_json("\u{feff}{ \"scenes\": [] }"));
    assert!(!is_timeline_json(r#"{ "input": "a.wav", "pipeline": [] }"#));
    assert!(!is_timeline_json("không phải json"));
}

#[test]
fn cached_captions_match_direct_rendering_including_karaoke() {
    let d = TempDir::new("capcache");
    let bg = Rgba::new(20, 40, 60, 255);
    d.png("a.png", bg);
    std::fs::write(
        d.0.join("c.srt"),
        "1\n00:00:00,000 --> 00:00:01,000\nXin chào Việt Nam hôm nay\n\n2\n00:00:01,200 --> 00:00:02,000\nCâu thứ hai nè\n",
    )
    .unwrap();
    for karaoke in [false, true] {
        let text = format!(
            r#"{{ "video": {{ "width": 320, "height": 240, "fps": 10 }},
                 "captions": {{ "srt": "c.srt", "size_px": 34, "karaoke": {karaoke}, "backdrop": true }},
                 "scenes": [ {{ "image": "a.png", "duration": 2.0 }} ] }}"#
        );
        let (tl, _) = load(&text, &d.0, &reg()).unwrap();
        let mut r = Renderer::new(&tl, &d.0).unwrap();
        let direct = render::build_captions(tl.captions.as_ref().unwrap(), &d.0, &mut Vec::new()).unwrap();
        // 0.0 → 0.9 đi qua nhiều trạng thái karaoke; 1.1 không có chữ; 1.3+ là câu thứ hai.
        for k in [0u64, 1, 3, 5, 7, 9, 11, 13, 16, 19] {
            let t = Time::from_secs_f64(k as f64 / 10.0);
            let got = r.render_at(t, k).unwrap();
            let mut want = Frame::filled(320, 240, bg).unwrap();
            direct.apply(&mut want, &nz_core::Ctx { time: t, frame_index: k, fps: tl.video.fps }).unwrap();
            let worst = got.data().iter().zip(want.data()).map(|(a, b)| (*a as i32 - *b as i32).abs()).max().unwrap();
            assert!(worst <= 2, "karaoke={karaoke} t={t:?}: lệch tối đa {worst}");
        }
    }
}


// ───────────────────────── jump_cut ─────────────────────────

/// Giọng 5,5 s: lặng 0,5 | tiếng 1,0 | lặng 2,0 | tiếng 1,0 | lặng 1,0. Với TrimOptions mặc định bỏ: đầu [0;0,4),
/// giữa [1,725;3,275), đuôi [4,6;5,5) = 2,85 s; còn 2,65 s.
fn jump_voice(d: &TempDir) {
    d.wav_pattern("v.wav", &[(0.5, false), (1.0, true), (2.0, false), (1.0, true), (1.0, false)]);
}

fn jump_spec(extra_audio: &str, extra: &str, scenes: &str) -> String {
    format!(
        r#"{{ "video": {{ "width": 320, "height": 240, "fps": 10 }},
             "audio": {{ "voice": "v.wav", "jump_cut": {extra_audio} }},
             {extra}
             "scenes": [ {scenes} ] }}"#
    )
}

const TWO_PLAIN: &str = r#"{ "image": "a.png", "duration": 3.0 }, { "image": "b.png", "duration": 2.5 }"#;

fn center(f: &Frame) -> Rgba {
    f.pixel(160, 120).unwrap()
}

#[test]
fn jump_cut_cat_hinh_tieng_va_chu_dong_bo() {
    let d = TempDir::new("jump_sync");
    d.png("a.png", RED);
    d.png("b.png", BLUE);
    jump_voice(&d);
    std::fs::write(
        d.0.join("c.srt"),
        "1\n00:00:00,550 --> 00:00:01,350\nXin chào Việt Nam\n\n2\n00:00:02,000 --> 00:00:03,000\nnằm trong đoạn bỏ\n\n3\n00:00:03,620 --> 00:00:04,370\nTạm biệt các bạn\n",
    )
    .unwrap();
    let caps = r#""captions": { "srt": "c.srt", "size_px": 40 },"#;
    let (tl, _) = load(&jump_spec(r#"{ "srt_out": "out/c_cut.srt" }"#, caps, TWO_PLAIN), &d.0, &reg()).unwrap();
    let (rep, sink) = render(&tl, &d.0);
    let s = sink.borrow();

    // Độ dài: 5,5 s - 2,85 s = 2,65 s -> 27 khung @10 fps; hình, tiếng đều khớp.
    assert_eq!(rep.frames, 27);
    assert_eq!(s.frames.len(), 27);
    assert!((rep.duration_s - 2.65).abs() < 0.11, "{}", rep.duration_s);
    assert_eq!(s.audio_frames, SAMPLE_RATE as usize * 27 / 10);
    assert!(s.finished && s.frames.windows(2).all(|w| w[0].pts < w[1].pts), "pts phải tăng đơn điệu");

    // Hình nhảy qua mối cắt: khung 13 (gốc 1,7 s) còn cảnh đỏ, khung 14 (gốc 3,35 s) đã sang cảnh xanh.
    assert_eq!(center(&s.frames[0]), RED);
    assert_eq!(center(&s.frames[13]), RED);
    assert_eq!(center(&s.frames[14]), BLUE);
    assert_eq!(center(&s.frames[26]), BLUE);

    // Chữ đi theo hình: câu 1 (gốc 0,55-1,35) -> 0,15-0,95; câu 3 (gốc 3,62-4,37) -> 1,67-2,42; câu 2 nằm trong đoạn bỏ.
    let bright = |f: &Frame| f.data().as_chunks::<4>().0.iter().filter(|p| p[0] > 210).count();
    let shown: Vec<usize> = (0..27).filter(|&i| bright(&s.frames[i]) > 50).collect();
    let want: Vec<usize> = (2..=9).chain(17..=24).collect();
    assert_eq!(shown, want, "chữ phải hiện đúng các khung sau khi cắt");

    // Báo cáo + file SRT đã dịch mốc.
    let jc = rep.jump_cut.as_ref().expect("có báo cáo jump_cut");
    assert_eq!(jc.removed.len(), 3, "{jc:?}");
    assert!((jc.removed_s - 2.85).abs() < 0.02 && (jc.original_s - 5.5).abs() < 1e-9 && (jc.final_s - 2.65).abs() < 0.02, "{jc:?}");
    assert!((jc.removed[1][0] - 1.725).abs() < 0.015 && (jc.removed[1][1] - 3.275).abs() < 0.015, "{:?}", jc.removed);
    let out = std::fs::read_to_string(d.0.join("out").join("c_cut.srt")).unwrap();
    assert_eq!(std::path::Path::new(jc.srt_out.as_ref().unwrap()), d.0.join("out").join("c_cut.srt"));
    let cues = nz_text::parse_srt(&out).unwrap();
    assert_eq!(cues.len(), 2, "câu nằm trong đoạn bỏ phải bị loại: {out}");
    assert!((cues[0].start.as_secs_f64() - 0.15).abs() < 0.015 && (cues[1].start.as_secs_f64() - 1.67).abs() < 0.03, "{out}");
}

#[test]
fn jump_cut_khong_cat_gi_thi_giong_het_khong_co_jump_cut() {
    let d = TempDir::new("jump_none");
    d.png("a.png", RED);
    d.png("b.png", BLUE);
    d.wav("v.wav", 5.0); // giọng liền, không có quãng lặng nào
    let plain = format!(r#"{{ "video": {{ "width": 320, "height": 240, "fps": 10 }}, "audio": {{ "voice": "v.wav" }}, "scenes": [ {TWO_PLAIN} ] }}"#);
    let (tl0, _) = load(&plain, &d.0, &reg()).unwrap();
    let (rep0, a) = render(&tl0, &d.0);
    let (tl1, _) = load(&jump_spec("true", "", TWO_PLAIN), &d.0, &reg()).unwrap();
    assert!(tl1.audio.as_ref().unwrap().jump_cut.is_some());
    let (rep1, b) = render(&tl1, &d.0);
    assert!(rep1.jump_cut.is_none(), "không có đoạn nào bị bỏ thì không báo jump_cut");
    assert_eq!(rep0.frames, rep1.frames);
    let (a, b) = (a.borrow(), b.borrow());
    assert_eq!(a.audio_frames, b.audio_frames);
    assert!(a.frames.iter().zip(&b.frames).all(|(x, y)| x.pts == y.pts && !x.data().is_empty() && center(x) == center(y)));

    // `false` là tắt.
    let (tl2, _) = load(&jump_spec("false", "", TWO_PLAIN), &d.0, &reg()).unwrap();
    assert!(tl2.audio.as_ref().unwrap().jump_cut.is_none());
}

#[test]
fn jump_cut_canh_bao_khi_doan_bi_cat_roi_vao_chuyen_canh() {
    let d = TempDir::new("jump_trans");
    d.png("a.png", RED);
    d.png("b.png", BLUE);
    jump_voice(&d);
    // Chuyển cảnh 2,6-3,0 s nằm trọn trong đoạn bỏ [1,725; 3,275).
    let scenes = r#"{ "image": "a.png", "duration": 3.0 }, { "image": "b.png", "duration": 2.9, "transition_in": { "type": "fade", "duration": 0.4 } }"#;
    let (tl, _) = load(&jump_spec("true", "", scenes), &d.0, &reg()).unwrap();
    let (rep, sink) = render(&tl, &d.0);
    let w: Vec<_> = rep.warnings.iter().filter(|w| w.path == "scenes[1].transition_in").collect();
    assert_eq!(w.len(), 1, "{:?}", rep.warnings);
    assert!(w[0].message.contains("chuyển cảnh") && w[0].message.contains("1.7"), "{}", w[0].message);
    assert_eq!(sink.borrow().frames.len() as u64, rep.frames);

    // Chuyển cảnh nằm ngoài mọi đoạn bị bỏ thì không cảnh báo (2 cảnh nối ở 0,5-0,9 s, nằm trong phần giữ lại).
    let scenes = r#"{ "image": "a.png", "duration": 1.0 }, { "image": "b.png", "duration": 4.9, "transition_in": { "type": "fade", "duration": 0.4 } }"#;
    let (tl, _) = load(&jump_spec("true", "", scenes), &d.0, &reg()).unwrap();
    let (rep, _) = render(&tl, &d.0);
    assert!(rep.warnings.iter().all(|w| w.path != "scenes[1].transition_in"), "{:?}", rep.warnings);
}

#[test]
fn jump_cut_dry_run_va_preview_tinh_tren_video_da_cat() {
    let d = TempDir::new("jump_dry");
    d.png("a.png", RED);
    d.png("b.png", BLUE);
    jump_voice(&d);
    let (tl, _) = load(&jump_spec("true", "", TWO_PLAIN), &d.0, &reg()).unwrap();
    let rep = dry_run(&tl, &d.0, &reg()).unwrap();
    assert_eq!(rep.frames, 27);
    assert!((rep.duration_s - 2.65).abs() < 0.11 && rep.jump_cut.is_some() && !rep.wrote);
    assert!(rep.ms_per_frame >= 0.0 && rep.probed_frames > 0);

    // `preview --at` là giây trên video SAU khi cắt: 1,3 s còn cảnh đỏ, 1,4 s đã sang cảnh xanh.
    for (at, want) in [(1.3, RED), (1.4, BLUE)] {
        let png = d.0.join(format!("p{at}.png"));
        preview(&tl, &d.0, at, &png).unwrap();
        let img = nz_image::load_image(&png).unwrap();
        assert_eq!(center(&img), want, "preview tại {at}s");
    }
}

#[test]
fn jump_cut_doc_tuy_chon_va_bao_loi_ro_rang() {
    let ok = r#"{ "audio": { "voice": "v.wav", "jump_cut": { "threshold_db": -45, "min_silence_ms": 300, "pad_ms": 80, "max_gap_ms": null } },
                  "scenes": [ { "image": "a.png", "duration": 1 } ] }"#;
    let (tl, _) = parse(ok, &reg()).unwrap();
    let o = &tl.audio.unwrap().jump_cut.unwrap().options;
    assert_eq!((o.threshold_db, o.min_silence_ms, o.pad_ms, o.max_gap_ms), (-45.0, 300, 80, None));

    let (tl, _) = parse(r#"{ "audio": { "voice": "v.wav", "jump_cut": { "max_gap_ms": 600 } }, "scenes": [ { "image": "a.png", "duration": 1 } ] }"#, &reg()).unwrap();
    assert_eq!(tl.audio.unwrap().jump_cut.unwrap().options.max_gap_ms, Some(600));

    let bad = r#"{ "audio": { "voice": "v.wav", "jump_cut": { "threshold": -45, "pad_ms": 5000, "srt_out": "x.txt" } },
                  "scenes": [ { "image": "a.png", "duration": 1 } ] }"#;
    let errs: Vec<Issue> = parse(bad, &reg()).unwrap_err().into_iter().filter(Issue::is_error).collect();
    let has = |path: &str, needle: &str| errs.iter().any(|i| i.path == path && i.message.contains(needle));
    assert!(has("audio.jump_cut.threshold", "threshold_db"), "{errs:#?}");
    assert!(has("audio.jump_cut.pad_ms", "ngoài khoảng"), "{errs:#?}");
    assert!(has("audio.jump_cut.srt_out", ".srt"), "{errs:#?}");
    assert!(has("audio.jump_cut.srt_out", "captions"), "{errs:#?}");

    let e = parse(r#"{ "audio": { "voice": "v.wav", "jump_cut": 3 }, "scenes": [ { "image": "a.png", "duration": 1 } ] }"#, &reg()).unwrap_err();
    assert!(e.iter().any(|i| i.path == "audio.jump_cut" && i.message.contains("true/false")), "{e:#?}");

    // trim_silence trong pipeline vẫn bị cấm và gợi ý dùng jump_cut.
    let e = parse(r#"{ "audio": { "voice": "v.wav", "pipeline": [ { "op": "audio_trim_silence" } ] }, "scenes": [ { "image": "a.png", "duration": 1 } ] }"#, &reg()).unwrap_err();
    assert!(e.iter().any(|i| i.message.contains("audio.jump_cut")), "{e:#?}");
}


/// Dựng cùng một timeline phong phú bằng CPU và GPU rồi so từng khung. Phủ: Ken Burns, camera shake, fade in/out,
/// màu + vignette (hiệu ứng tĩnh), cả 8 kiểu chuyển cảnh, phụ đề karaoke và cảnh `contain` có nền mờ.
#[test]
fn backend_gpu_khop_cpu_trong_dung_sai_voi_moi_hieu_ung_va_chuyen_canh() {
    if !gpu_available() {
        return;
    }
    let d = TempDir::new("gpu_rich");
    for (name, v) in [("a.png", 0u32), ("b.png", 1), ("c.png", 2)] {
        nz_image::save_png(&crate::bench::synth_image(200, 300, v).unwrap(), d.0.join(name)).unwrap();
    }
    std::fs::write(
        d.0.join("c.srt"),
        "1\n00:00:00,100 --> 00:00:02,000\nXin chào Việt Nam\n\n2\n00:00:02,200 --> 00:00:04,400\nTạm biệt các bạn nhé\n",
    )
    .unwrap();
    let scene = |img: &str, tr: &str, fx: &str, fit: &str| {
        let t = if tr.is_empty() { String::new() } else { format!(r#""transition_in": {{ "type": "{tr}", "duration": 0.3 }},"#) };
        format!(r#"{{ "image": "{img}", "duration": 0.9, "fit": "{fit}", {t} "effects": [ {fx} ] }}"#)
    };
    let scenes = [
        scene("a.png", "", r##"{ "op": "ken_burns", "start_scale": 1.0, "end_scale": 1.3, "from_x": 0.4, "to_x": 0.6 }, { "op": "fade_in", "duration": 0.3 }"##, "cover"),
        scene("b.png", "slide_left", r#"{ "op": "camera_shake", "amplitude_px": 8, "start": 0.2, "duration": 0.5 }"#, "cover"),
        scene("c.png", "zoom_in", r#"{ "op": "color", "preset": "comic_vibrant" }, { "op": "vignette", "strength": 0.4, "softness": 0.5 }"#, "contain"),
        scene("a.png", "fade", "", "cover"),
        scene("b.png", "slide_right", "", "cover"),
        scene("c.png", "slide_up", "", "cover"),
        scene("a.png", "slide_down", "", "cover"),
        scene("b.png", "zoom_out", "", "cover"),
        scene("c.png", "glitch", r##"{ "op": "fade_out", "duration": 0.3, "color": "#102030" }"##, "cover"),
    ]
    .join(",");
    let text = format!(
        r#"{{ "video": {{ "width": 160, "height": 240, "fps": 10 }},
             "captions": {{ "srt": "c.srt", "size_px": 22, "karaoke": true }},
             "scenes": [ {scenes} ] }}"#
    );
    let (tl, _) = load(&text, &d.0, &reg()).unwrap();
    let (cpu_rep, cpu) = render(&tl, &d.0);
    let (rep, gpu) = render_with(&tl, &d.0, &RenderOptions { backend: Backend::Gpu, gpu: None }).unwrap();
    assert_eq!(rep.backend, "gpu");
    assert_eq!(rep.frames, cpu_rep.frames);
    let (a, b) = (cpu.borrow(), gpu.borrow());
    assert_eq!(a.frames.len(), b.frames.len());
    let (mut worst, mut worst_i, mut min_psnr) = (0u8, 0usize, f64::INFINITY);
    for (i, (x, y)) in a.frames.iter().zip(&b.frames).enumerate() {
        assert_eq!(x.pts, y.pts, "khung {i}");
        let diff = nz_core::compare(x, y).unwrap();
        if diff.max_diff > worst {
            (worst, worst_i) = (diff.max_diff, i);
        }
        min_psnr = min_psnr.min(diff.psnr_db);
        // Glitch xé dải theo số ngẫu nhiên tất định, các kiểu còn lại là phép nội suy: dung sai chung của hợp đồng GPU.
        assert!(diff.within(6), "khung {i} (t={:.2}s) lệch CPU quá dung sai: {diff:?}", i as f64 / 10.0);
    }
    eprintln!("[gpu vs cpu] {} khung: lệch lớn nhất {worst}/255 ở khung {worst_i}, PSNR thấp nhất {min_psnr:.1} dB", a.frames.len());
    assert!(min_psnr >= 38.0, "PSNR thấp nhất {min_psnr}");
}


/// Chạy thật qua `run_file_with` với `--backend gpu`: khung đi thẳng từ VRAM vào bộ mã hóa phần cứng, MP4 đọc lại được
/// đủ số khung, đúng kích thước, đúng thời lượng; báo cáo nêu bộ mã hóa thực sự đã dùng.
#[cfg(windows)]
#[test]
fn backend_gpu_ghi_mp4_that_qua_ma_hoa_tu_vram_va_doc_lai_duoc() {
    use nz_core::VideoReader;
    if !gpu_available() {
        return;
    }
    let d = TempDir::new("gpu_mp4");
    for (name, v) in [("a.png", 0u32), ("b.png", 1)] {
        nz_image::save_png(&crate::bench::synth_image(300, 400, v).unwrap(), d.0.join(name)).unwrap();
    }
    d.wav("v.wav", 2.0);
    let text = r#"{ "output": "out/x.mp4", "video": { "width": 640, "height": 360, "fps": 30 },
        "audio": { "voice": "v.wav" },
        "scenes": [ { "image": "a.png", "duration": 1.2, "effects": [ { "op": "ken_burns", "end_scale": 1.2 } ] },
                    { "image": "b.png", "duration": 1.2, "transition_in": { "type": "slide_left", "duration": 0.4 } } ] }"#;
    let spec = d.0.join("t.json");
    std::fs::write(&spec, text).unwrap();
    let rep = crate::run_file_with(&spec, &reg(), true, &RenderOptions { backend: Backend::Gpu, gpu: None }, &mut |_, _| {}).unwrap();
    assert_eq!(rep.backend, "gpu");
    assert!(rep.encoder.as_deref().is_some_and(|e| !e.is_empty()), "báo cáo phải nêu bộ mã hóa: {:?}", rep.encoder);
    assert_eq!(rep.frames, 60); // 2,0 s (giọng dài hơn hình 2,0 s) @30 fps

    let mut r = nz_videoio_mf::MfVideoReader::open(d.0.join("out").join("x.mp4")).unwrap();
    assert_eq!((r.info().width, r.info().height), (640, 360));
    let mut gpu_frames = Vec::new();
    let mut last_pts = None;
    while let Some(f) = r.read_frame().unwrap() {
        if let Some(p) = last_pts {
            assert!(f.pts > p, "pts phải tăng đơn điệu");
        }
        last_pts = Some(f.pts);
        gpu_frames.push(f);
    }
    let n = gpu_frames.len() as u64;
    assert!((n as i64 - rep.frames as i64).abs() <= 1, "đọc lại {n} khung, kỳ vọng {}", rep.frames);
    drop(r); // giải phóng file trước khi ghi đè bằng lần chạy CPU
    // Cùng timeline bằng CPU cho cùng số khung.
    let cpu = crate::run_file_with(&spec, &reg(), true, &RenderOptions { backend: Backend::Cpu, gpu: None }, &mut |_, _| {}).unwrap();
    assert_eq!((cpu.backend.as_str(), cpu.frames), ("cpu", rep.frames));
    // Hai MP4 (bộ mã hóa khác nhau, có mất mát) phải trông như nhau: PSNR giữa các khung tương ứng đủ cao.
    let mut r = nz_videoio_mf::MfVideoReader::open(d.0.join("out").join("x.mp4")).unwrap();
    let mut cpu_frames = Vec::new();
    while let Some(f) = r.read_frame().unwrap() {
        cpu_frames.push(f);
    }
    assert!((cpu_frames.len() as i64 - gpu_frames.len() as i64).abs() <= 1);
    {
        // Cả hai MP4 phải khớp khung dựng chuẩn (CPU) cùng chỉ số: bắt lỗi bộ mã hóa đọc texture khi GPU chưa đổi xong.
        let (tl, _) = load(&std::fs::read_to_string(&spec).unwrap(), &d.0, &reg()).unwrap();
        let mut src = crate::open_source(&tl, &d.0, &RenderOptions { backend: Backend::Cpu, gpu: None }).unwrap();
        let fps = tl.video.fps;
        for i in (0..gpu_frames.len().min(cpu_frames.len())).step_by(5) {
            let truth = src.render_at(fps.frame_time(i as u64), i as u64).unwrap();
            let g = nz_core::compare(&gpu_frames[i], &truth).unwrap().psnr_db;
            let c = nz_core::compare(&cpu_frames[i], &truth).unwrap().psnr_db;
            assert!(g >= 25.0, "khung {i}: MP4 mã hóa từ VRAM lệch khung chuẩn ({g:.1} dB; MP4 CPU đạt {c:.1} dB)");
        }
    }
    for i in (0..gpu_frames.len().min(cpu_frames.len())).step_by(7) {
        let diff = nz_core::compare(&gpu_frames[i], &cpu_frames[i]).unwrap();
        assert!(diff.psnr_db >= 25.0, "khung {i}: MP4 GPU lệch MP4 CPU quá nhiều: {diff:?}");
    }
}

#[cfg(windows)]
#[test]
fn erase_regions_xoa_chu_khop_giua_cpu_va_gpu_va_dung_moc_thoi_gian() {
    if !gpu_available() {
        return;
    }
    let d = TempDir::new("erase_cpu_gpu");
    // Ảnh nền 160x120 màu xanh lá (40, 160, 80) có vết chữ trắng 24x24 ở giữa (68..92, 44..68).
    let mut bg = Frame::filled(160, 120, Rgba::new(40, 160, 80, 255)).unwrap();
    for y in 44..68u32 {
        for x in 68..92u32 {
            bg.set_pixel(x, y, Rgba::new(250, 250, 250, 255));
        }
    }
    nz_image::save_png(&bg, d.0.join("bg.png")).unwrap();

    // Mặt nạ ROI 96x72 đặt tại (32, 24): vùng chữ = 255, vành nền = 0.
    let mut mask = Frame::filled(96, 72, Rgba::new(0, 0, 0, 255)).unwrap();
    for y in 20..44u32 {
        for x in 36..60u32 {
            mask.set_pixel(x, y, Rgba::new(255, 255, 255, 255));
        }
    }
    nz_image::save_png(&mask, d.0.join("mask.png")).unwrap();

    // Clean plate khớp nền xung quanh, có màu xanh dương (20, 90, 220) ở tâm.
    let mut clean = Frame::filled(96, 72, Rgba::new(40, 160, 80, 255)).unwrap();
    for y in 20..44u32 {
        for x in 36..60u32 {
            clean.set_pixel(x, y, Rgba::new(20, 90, 220, 255));
        }
    }
    nz_image::save_png(&clean, d.0.join("clean.png")).unwrap();

    let text = r#"{
        "video": { "width": 160, "height": 120, "fps": 10 },
        "scenes": [ { "image": "bg.png", "duration": 2.0 } ],
        "erase_regions": [
            { "start": 0.4, "end": 1.0, "x": 32, "y": 24, "w": 96, "h": 72, "mask": "mask.png", "clean_plate": "clean.png" },
            { "start": 1.2, "end": 1.8, "x": 32, "y": 24, "w": 96, "h": 72, "mask": "mask.png" }
        ]
    }"#;
    let (tl, _) = load(text, &d.0, &reg()).unwrap();
    let mut cpu = crate::open_source(&tl, &d.0, &RenderOptions { backend: Backend::Cpu, gpu: None }).unwrap();
    let mut gpu = crate::open_source(&tl, &d.0, &RenderOptions { backend: Backend::Gpu, gpu: None }).unwrap();

    // t=0.1s: ngoài vùng xóa -> vết trắng vẫn nguyên
    let fc0 = cpu.render_at(Time::from_secs_f64(0.1), 1).unwrap();
    let fg0 = gpu.render_at(Time::from_secs_f64(0.1), 1).unwrap();
    assert_eq!(fc0.pixel(80, 56).unwrap().r, 250);
    assert_eq!(fg0.pixel(80, 56).unwrap().r, 250);

    // t=0.6s: vùng 1 có clean_plate khớp nền -> mượn đúng xanh dương (20, 90, 220)
    let fc1 = cpu.render_at(Time::from_secs_f64(0.6), 6).unwrap();
    let fg1 = gpu.render_at(Time::from_secs_f64(0.6), 6).unwrap();
    assert_eq!(fc1.pixel(80, 56).unwrap(), Rgba::new(20, 90, 220, 255));
    assert!(nz_core::compare(&fc1, &fg1).unwrap().max_diff <= 2);

    // t=1.5s: vùng 2 không có clean_plate -> Push-Pull lấp đúng màu xanh lá (40, 160, 80)
    let fc2 = cpu.render_at(Time::from_secs_f64(1.5), 15).unwrap();
    let fg2 = gpu.render_at(Time::from_secs_f64(1.5), 15).unwrap();
    let p_gpu = fg2.pixel(80, 56).unwrap();
    assert!((p_gpu.r as i32 - 40).abs() <= 3 && (p_gpu.g as i32 - 160).abs() <= 3 && (p_gpu.b as i32 - 80).abs() <= 3, "{p_gpu:?}");
    assert!(nz_core::compare(&fc2, &fg2).unwrap().max_diff <= 3);
}

// ───────────────────────── overlays (logo/icon che vật chuyển động) ─────────────────────────

/// Logo vuông 20x20 vàng đặc (255,255,0), có viền trong suốt rộng 4px; điểm trong suốt mang màu ĐEN nên nếu co ảnh
/// mà không nhân alpha trước, kênh xanh lá (g) ở mép sẽ bị kéo xuống -> viền tối.
fn write_logo(d: &TempDir) {
    let mut f = Frame::filled(20, 20, Rgba::new(0, 0, 0, 0)).unwrap();
    for y in 4..16u32 {
        for x in 4..16u32 {
            f.set_pixel(x, y, Rgba::new(255, 255, 0, 255));
        }
    }
    nz_image::save_png(&f, d.0.join("logo.png")).unwrap();
}

fn overlay_tl(overlays: &str) -> String {
    format!(
        r#"{{ "video": {{ "width": 200, "height": 100, "fps": 10 }},
             "scenes": [ {{ "image": "bg.png", "duration": 3.0 }} ],
             "overlays": {overlays} }}"#
    )
}

#[test]
fn overlays_di_theo_duong_di_va_chi_hien_trong_khoang_thoi_gian() {
    let d = TempDir::new("ov_path");
    d.png("bg.png", Rgba::new(0, 0, 255, 255));
    write_logo(&d);
    // 0.5s..2.5s: logo 20x20 trượt từ x=10 (t=0.5) sang x=110 (t=2.5) ở y=40.
    let text = overlay_tl(r#"[{ "image": "logo.png", "start": 0.5, "end": 2.5, "path": [[0.5, 10, 40, 20, 20], [2.5, 110, 40, 20, 20]] }]"#);
    let (tl, _) = load(&text, &d.0, &reg()).unwrap();
    let (_, sink) = render(&tl, &d.0);
    let s = sink.borrow();
    let red_cx = |f: &Frame| -> Option<f32> {
        let (mut sx, mut n) = (0.0f64, 0.0f64);
        for y in 0..f.height() {
            for x in 0..f.width() {
                let p = f.pixel(x, y).unwrap();
                if p.r > 200 && p.g > 200 {
                    sx += x as f64;
                    n += 1.0;
                }
            }
        }
        (n > 20.0).then(|| (sx / n) as f32)
    };
    assert!(red_cx(&s.frames[2]).is_none(), "t=0.2 chưa tới giờ: không có logo");
    let a = red_cx(&s.frames[10]).expect("t=1.0 phải có logo");   // x = 10 + 100*(0.5/2.0) = 35 -> tâm 35+10
    let b = red_cx(&s.frames[20]).expect("t=2.0 phải có logo");   // x = 85 -> tâm 95
    assert!((a - 45.0).abs() < 2.5, "tâm logo ở 1.0s = {a}");
    assert!((b - 95.0).abs() < 2.5, "tâm logo ở 2.0s = {b}");
    assert!(red_cx(&s.frames[27]).is_none(), "t=2.7 đã hết giờ: logo biến mất");
}

#[test]
fn overlays_do_mo_va_mep_trong_suot_khong_bi_vien_den() {
    let d = TempDir::new("ov_alpha");
    d.png("bg.png", Rgba::new(255, 255, 255, 255));
    write_logo(&d);
    // Phóng logo 20x20 lên 60x60 ở (50, 20), độ mờ 0.5 trên nền trắng: phần vàng đặc -> (255, 255, 127).
    let text = overlay_tl(r#"[{ "image": "logo.png", "start": 0, "end": 3, "x": 50, "y": 20, "w": 60, "h": 60, "opacity": 0.5 }]"#);
    let (tl, _) = load(&text, &d.0, &reg()).unwrap();
    let (_, sink) = render(&tl, &d.0);
    let f = &sink.borrow().frames[3];
    let mid = f.pixel(80, 50).unwrap();
    assert!(mid.r > 250 && mid.g > 250 && (mid.b as i32 - 127).abs() <= 3, "tâm logo {mid:?}");
    // Quanh mép chuyển sang trong suốt không được có điểm tối hơn cả nền trắng lẫn vàng mờ (đều g = 255) -> không có viền đen.
    let darkest = (0..f.height()).flat_map(|y| (0..f.width()).map(move |x| (x, y))).map(|(x, y)| f.pixel(x, y).unwrap().g).min().unwrap();
    assert!(darkest >= 250, "có viền tối quanh logo (g min = {darkest}); đúng ra mọi điểm đều g=255");
}

#[test]
fn overlays_bao_loi_ro_rang() {
    let d = TempDir::new("ov_err");
    d.png("bg.png", Rgba::new(0, 0, 0, 255));
    write_logo(&d);
    let err = |ov: &str| -> String {
        match load(&overlay_tl(ov), &d.0, &reg()) {
            Ok(_) => String::new(),
            Err(issues) => issues.iter().map(|i| format!("{} {}", i.path, i.message)).collect::<Vec<_>>().join(" | "),
        }
    };
    assert!(err(r#"[{ "image": "logo.png", "start": 0, "end": 1, "x": 1, "y": 1 }]"#).contains("overlays[0]"), "thiếu w/h phải báo lỗi");
    assert!(err(r#"[{ "image": "logo.png", "start": 0, "end": 1, "x": 1, "y": 1, "w": 5, "h": 5, "path": [[0,1,1,5,5]] }]"#).contains("path"));
    assert!(err(r#"[{ "image": "logo.png", "start": 0, "end": 2, "path": [[1,0,0,5,5],[1,1,1,5,5]] }]"#).contains("lớn hơn mốc trước"));
    assert!(err(r#"[{ "image": "logo.png", "start": 0, "end": 2, "path": [[1,0,0,5]] }]"#).contains("5 số"));
    assert!(err(r#"[{ "image": "khong_co.png", "start": 0, "end": 1, "x": 0, "y": 0, "w": 5, "h": 5 }]"#).contains("không tìm thấy"));
    assert!(err(r#"[{ "image": "logo.png", "start": 0, "end": 1, "x": 0, "y": 0, "w": 5, "h": 5, "opacty": 1 }]"#).contains("opacity"));
    assert_eq!(err(r#"[{ "image": "logo.png", "start": 0, "end": 1, "x": 0, "y": 0, "w": 5, "h": 5 }]"#), "");
}

#[cfg(windows)]
#[test]
fn overlays_khop_giua_cpu_va_gpu() {
    if !gpu_available() {
        return;
    }
    let d = TempDir::new("ov_cpu_gpu");
    d.png("bg.png", Rgba::new(30, 120, 200, 255));
    write_logo(&d);
    let text = overlay_tl(
        r#"[{ "image": "logo.png", "start": 0.2, "end": 2.8, "opacity": 0.8,
              "path": [[0.2, 5, 10, 24, 24], [1.5, 80, 30, 40, 40], [2.8, 150, 60, 24, 24]] }]"#,
    );
    let (tl, _) = load(&text, &d.0, &reg()).unwrap();
    let mut cpu = crate::open_source(&tl, &d.0, &RenderOptions { backend: Backend::Cpu, gpu: None }).unwrap();
    let mut gpu = crate::open_source(&tl, &d.0, &RenderOptions { backend: Backend::Gpu, gpu: None }).unwrap();
    for (i, t) in [0.1f64, 0.5, 1.5, 2.2, 2.9].iter().enumerate() {
        let fc = cpu.render_at(Time::from_secs_f64(*t), i as u64).unwrap();
        let fg = gpu.render_at(Time::from_secs_f64(*t), i as u64).unwrap();
        let diff = nz_core::compare(&fc, &fg).unwrap().max_diff;
        assert!(diff <= 3, "t={t}: CPU và GPU lệch {diff}");
    }
    let f = cpu.render_at(Time::from_secs_f64(1.5), 15).unwrap();
    assert!(f.pixel(100, 50).unwrap().r > 150, "logo phải hiện ở giữa lúc 1.5s");
}

#[test]
fn animation_a1_validation_and_backend() {
    let sample = include_str!("../../../examples/bong/story.json");
    let tl = parse(sample, &reg()).unwrap().0;
    assert!(backend::auto_prefers_gpu(&tl));
    assert!(resolve_gpu(&tl, &RenderOptions { backend: Backend::Cpu, gpu: None }).unwrap().is_none());
    assert!(resolve_gpu(&tl, &RenderOptions { backend: Backend::Gpu, gpu: Some(99) }).is_err());
    for (key, bad) in [
        ("path", serde_json::json!([[1,0,0],[1,10,20]])),
        ("scale", serde_json::json!(-1)),
        ("lip_sync", serde_json::json!({"mode":"energy"})),
        ("blink", serde_json::json!({"mode":"manual","at":[8.1]})),
        ("actions", serde_json::json!([{"name":"idle","start":4,"end":3}])),
    ] {
        let mut json: serde_json::Value = serde_json::from_str(sample).unwrap();
        json["animation"]["actors"][0][key] = bad;
        assert!(parse(&json.to_string(), &reg()).is_err(), "{key}");
    }
}

#[test]
fn animation_a1_random_seek_blink_flip_and_fade() {
    let d = TempDir::new("actors_a1");
    d.png("bg.png", BLUE);
    d.png("body.png", RED);
    let dot = Frame::filled(4, 4, Rgba::WHITE).unwrap();
    nz_image::save_png(&dot, d.0.join("dot.png")).unwrap();
    nz_image::save_png(&Frame::new(4, 4).unwrap(), d.0.join("none.png")).unwrap();
    let rig = serde_json::json!({
        "version":1, "size":[64,48], "anchor":[32,24],
        "poses":{"rest":{"image":"body.png","face":[8,12]}},
        "eyes":{"open":"dot.png","closed":"none.png","offset":[2,0]},
        "mouth":{"closed":"none.png","offset":[0,0]},
        "actions":{"idle":{"poses":["rest"]}}
    });
    std::fs::write(d.0.join("rig.json"),rig.to_string()).unwrap();
    let json = serde_json::json!({
        "video":{"width":64,"height":48,"fps":30},
        "scenes":[{"image":"bg.png","duration":2}],
        "animation":{"version":1,"actors":[{
            "id":"a","rig":"rig.json","start":0,"end":1.8,"path":[[0,32,24]],
            "facing":"left","fade_in":0.4,"blink":{"mode":"manual","at":[1]}
        }]}
    });
    let tl = load(&json.to_string(), &d.0, &reg()).unwrap().0;
    let mut r = Renderer::new(&tl, &d.0).unwrap();
    let mut at = |i:u64| r.render_at(tl.video.fps.frame_time(i), i).unwrap();
    let seq: Vec<_> = (0..60).map(&mut at).collect();
    for i in (0usize..60).step_by(3).rev() { assert_eq!(at(i as u64), seq[i]); }
    assert_eq!(seq[0].pixel(51,13), Some(BLUE));
    assert_eq!(seq[15].pixel(51,13), Some(Rgba::WHITE));
    assert_eq!(seq[15].pixel(11,13), Some(RED));
    assert_eq!(seq[30].pixel(51,13), Some(RED));
    assert_eq!(seq[54].pixel(51,13), Some(BLUE));
    let faded = seq[6].pixel(51,13).unwrap();
    assert!((141..=144).contains(&faded.r) && (226..=229).contains(&faded.b));
}

#[path = "lip_tests.rs"]
mod lip_tests;

#[path = "gpu_actor_tests.rs"]
mod gpu_actor_tests;

#[test]
fn gpu_reuses_pose_during_translation_and_fade() {
    use crate::backend::FrameSource;
    let Ok(ctx) = crate::gpu::open_context(None) else { return };
    let base = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../examples/bong");
    let text = serde_json::json!({
        "video":{"width":640,"height":360,"fps":30},
        "scenes":[{"image":"meadow.png","duration":2}],
        "animation":{"version":1,"actors":[{
            "id":"bong","rig":"rig-a2.json","start":0,"end":2,
            "path":[[0,160,340],[2,480,340]],"scale":0.5,
            "fade_in":1,"fade_out":1,"blink":{"mode":"manual","at":[]}
        }]}
    });
    let (tl, _) = load(&text.to_string(), &base, &reg()).unwrap();
    let mut gpu = crate::gpu::GpuRenderer::new(&tl, &base, ctx).unwrap();
    for i in [2, 6, 15, 30, 40, 59] {
        let t = Time::from_secs_f64(i as f64 / 30.0);
        gpu.render_native(t, i).unwrap();
    }
    assert_eq!(gpu.actor_cache.misses, 1);
}

#[path = "scene_actor_tests.rs"]
mod scene_actor_tests;

#[path = "viseme_tests.rs"]
mod viseme_tests;

#[path = "skeleton_tests.rs"]
mod skeleton_tests;
