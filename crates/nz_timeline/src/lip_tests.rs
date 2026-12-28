use super::*;
use serde_json::json;

// Red background and closed mouth, white half-mouth and blue open mouth.
// A single pixel thus checks the whole path from audio to composited frame.
fn scene(d: &TempDir, fps: f64, cut: bool) -> Value {
    d.png("red.png", RED);
    d.png("open.png", BLUE);
    d.png("half.png", Rgba::WHITE);
    let rig = json!({
        "version":1,"size":[64,48],"anchor":[0,0],
        "poses":{"rest":{"image":"red.png","face":[0,0]}},
        "actions":{"idle":{"poses":["rest"]}},
        "eyes":{"offset":[0,0],"open":"red.png","closed":"red.png"},
        "mouth":{"offset":[0,0],"closed":"red.png","half":"half.png","open":"open.png"}
    });
    std::fs::write(d.0.join("rig.json"), rig.to_string()).unwrap();
    json!({
      "video":{"width":64,"height":48,"fps":fps},
      "scenes":[{"image":"red.png","duration":5.5}],
      "audio":{"voice":"v.wav","jump_cut":cut},
      "animation":{"version":1,"actors":[{
        "id":"b","rig":"rig.json","path":[[0,0,0]],"start":0,"end":5.5,
        "lip_sync":{"start":0,"end":5.5,"mode":"adaptive"}
      }]}
    })
}

fn assert_reads<T>(expected: usize, action: impl FnOnce() -> T) -> T {
    VOICE_READS.with(|n| n.set(0));
    let r = action();
    VOICE_READS.with(|n| assert_eq!(n.get(), expected));
    r
}

#[test]
fn mouth_and_audio_share_one_clock_at_three_frame_rates() {
    let d = TempDir::new("lip_jump");
    jump_voice(&d);
    for fps in [24., 29.97, 30.] {
        for cut in [false, true] {
            let spec = scene(&d, fps, cut);
            let (tl, _) = load(&spec.to_string(), &d.0, &reg()).unwrap();
            let (report, sink) = assert_reads(1, || render(&tl, &d.0));
            assert_eq!(report.jump_cut.is_some(), cut);
            let frames = &sink.borrow().frames;
            let mut talking = false;
            let mut changes = vec![];
            for f in frames {
                let active = px(f) != RED;
                if active != talking {
                    changes.push(f.pts.as_secs_f64());
                    talking = active;
                }
            }
            let expected = if cut {
                [0.1, 1.1, 1.55, 2.55]
            } else {
                [0.5, 1.5, 3.5, 4.5]
            };
            eprintln!("lip edge times at {fps} fps cut={cut}: {changes:?}");
            assert_eq!(changes.len(), 4, "{fps} cut={cut} {changes:?}");
            for (t, want) in changes.iter().zip(expected) {
                assert!((t - want).abs() <= 0.080001, "{fps} cut={cut} {changes:?}");
            }
            let png = d.0.join("frame.png");
            for &fraction in &[0.04, 0.46, 0.75, 0.99] {
                let f = &frames[(fraction * frames.len() as f64) as usize];
                assert_reads(1, || preview(&tl, &d.0, f.pts.as_secs_f64(), &png).unwrap());
                assert_eq!(f.data(), nz_image::load_image(&png).unwrap().data());
            }
            let dry = assert_reads(1, || dry_run(&tl, &d.0, &reg()).unwrap());
            assert_eq!(dry.frames, report.frames);
        }
    }
}

#[test]
fn short_voice_closes_early_and_legacy_preview_skips_audio() {
    let d = TempDir::new("lip_short");
    d.wav("v.wav", 0.5);
    let mut spec = scene(&d, 30., false);
    let png = d.0.join("p.png");
    let (tl, _) = load(&spec.to_string(), &d.0, &reg()).unwrap();
    let rep = preview(&tl, &d.0, 0.7, &png).unwrap();
    assert!(rep
        .warnings
        .iter()
        .any(|w| w.to_string().contains("lip_sync.end")));
    assert_eq!(px(&nz_image::load_image(&png).unwrap()), RED);
    assert!(dry_run(&tl, &d.0, &reg())
        .unwrap()
        .warnings
        .iter()
        .any(|w| w.to_string().contains("lip_sync.end")));
    spec["animation"]["actors"][0]
        .as_object_mut()
        .unwrap()
        .remove("lip_sync");
    let (tl, _) = load(&spec.to_string(), &d.0, &reg()).unwrap();
    assert_reads(0, || preview(&tl, &d.0, 0.2, &png).unwrap());
}

#[test]
fn invalid_speech_is_rejected_at_check() {
    let d = TempDir::new("lip_bad");
    d.wav("v.wav", 1.);
    let spec = scene(&d, 30., false);
    for v in [
        json!({"mode":"unknown","start":0,"end":1}),
        json!({"mode":"energy","start":2,"end":2}),
        json!({"mode":"adaptive","start":0,"end":6}),
        json!({"mode":"energy","start":-1,"end":1}),
    ] {
        let mut bad = spec.clone();
        bad["animation"]["actors"][0]["lip_sync"] = v;
        assert!(parse(&bad.to_string(), &reg()).is_err());
    }
    let mut no_voice = spec.clone();
    no_voice.as_object_mut().unwrap().remove("audio");
    assert!(parse(&no_voice.to_string(), &reg()).is_err());
    let path = d.0.join("rig.json");
    let mut rig: Value = serde_json::from_slice(&std::fs::read(&path).unwrap()).unwrap();
    rig["mouth"].as_object_mut().unwrap().remove("half");
    std::fs::write(path, rig.to_string()).unwrap();
    assert!(load(&spec.to_string(), &d.0, &reg()).is_err());
}

#[test]
fn fallback_reuses_original_mouth_schedule() {
    let d = TempDir::new("lip_fallback");
    jump_voice(&d);
    let spec = scene(&d, 30., true);
    let (tl, _) = load(&spec.to_string(), &d.0, &reg()).unwrap();
    let (_, reference) = render(&tl, &d.0);
    let sink = Rc::new(RefCell::new(Sink::default()));
    let base = d.0.as_path();
    let tl = &tl;
    let build = |prepared: Arc<PreparedAnimation>| -> Result<BoxSource<'_>, RecipeError> {
        let first = Renderer::with_animation(tl, base, prepared.clone())?;
        let primary = Box::new(FaultySource::lost(first, 20));
        Ok(Box::new(FallbackSource::new(primary, move || {
            Ok(Box::new(Renderer::with_animation(tl, base, prepared.clone())?) as BoxSource<'_>)
        })))
    };
    assert_reads(1, || {
        render_video_core(
            tl,
            base,
            &reg(),
            Box::new(Mock(sink.clone())),
            &build,
            &mut |_, _| {},
        )
        .unwrap()
    });
    assert_eq!(reference.borrow().frames, sink.borrow().frames);
}

#[test]
fn mouth_stays_attached_to_actor_after_z_sort_and_random_scrub() {
    let d = TempDir::new("lip_layers");
    d.wav("v.wav", 5.5);
    let mut spec = scene(&d, 30., false);
    let mut other = spec["animation"]["actors"][0].clone();
    other["z"] = json!(-2);
    other["id"] = json!("silent");
    other["path"] = json!([[0, 32, 0]]);
    other["scale"] = json!(0.5);
    other.as_object_mut().unwrap().remove("lip_sync");
    spec["animation"]["actors"][0]["scale"] = json!(0.5);
    spec["animation"]["actors"][0]["lip_sync"] = json!({"start":1,"end":2,"mode":"energy"});
    spec["animation"]["actors"]
        .as_array_mut()
        .unwrap()
        .push(other);
    let (tl, _) = load(&spec.to_string(), &d.0, &reg()).unwrap();
    let mut r = Renderer::new(&tl, &d.0).unwrap();
    for i in [45, 60, 5, 59, 30, 29, 45, 75] {
        let f = r.render_at(tl.video.fps.frame_time(i), i).unwrap();
        let expected = if (30..60).contains(&i) { BLUE } else { RED };
        assert_eq!(f.pixel(15, 10), Some(expected));
        assert_eq!(f.pixel(45, 10), Some(RED));
    }
}

#[test]
fn missing_mouth_png_and_unknown_mode_are_reported() {
    let d = TempDir::new("lip_missing");
    let mut spec = scene(&d, 30., false);
    d.wav("v.wav", 1.0);
    let p = d.0.join("rig.json");
    let mut rig: Value = serde_json::from_slice(&std::fs::read(&p).unwrap()).unwrap();
    rig["mouth"]["open"] = json!("missing.png");
    std::fs::write(p, rig.to_string()).unwrap();
    let issues = load(&spec.to_string(), &d.0, &reg()).unwrap_err();
    assert!(issues.iter().any(|w| w.to_string().contains("missing.png")));
    spec["animation"]["actors"][0]["lip_sync"]["mode"] = json!("phoneme");
    assert!(parse(&spec.to_string(), &reg()).is_err());
}

fn dialogue_scene(d: &TempDir, cut: bool) -> Value {
    let mut spec = scene(d, 30., cut);
    d.wav("a.wav", 0.8);
    d.wav("b.wav", 0.8);
    spec["animation"]["actors"] = json!([
        {"id":"a","z":5,"scene":0,"rig":"rig.json","scale":0.5,"start":0,"end":5.5,"path":[[0,0,0]]},
        {"id":"b","z":1,"scene":0,"rig":"rig.json","scale":0.5,"start":0,"end":5.5,"path":[[0,32,0]]}
    ]);
    // Deliberately out of order, including a shared interval at 0.9–1.3 s.
    spec["audio"] = json!({"jump_cut":cut, "clips":[
        {"actor_id":"a","start":4.6,"file":"a.wav"},
        {"actor_id":"a","start":0.5,"file":"a.wav"},
        {"actor_id":"b","start":0.9,"file":"b.wav"}
    ]});
    spec
}

#[test]
fn clips_use_exact_sample_and_sum_once_across_transition() {
    let d = TempDir::new("dialogue_anchor");
    let mut spec = dialogue_scene(&d, false);
    let data = vec![0.34; 38400];
    write_wav(
        d.0.join("a.wav"),
        &AudioBuffer::from_mono(&data),
        WavFormat::Float32,
    )
    .unwrap();
    spec["scenes"] = json!([
        {"image":"red.png","duration":1.5},
        {"image":"red.png","duration":4.5,"transition_in":{"type":"fade","duration":0.5}}
    ]);
    spec["animation"]["actors"][0]
        .as_object_mut()
        .unwrap()
        .remove("scene");
    spec["animation"]["actors"][1]
        .as_object_mut()
        .unwrap()
        .remove("scene");
    let (tl, _) = load(&spec.to_string(), &d.0, &reg()).unwrap();
    let v = assert_reads(3, || read_voice(&tl, &d.0, true).unwrap());
    let buf = v.audio.unwrap();
    assert_eq!(buf.frames(), 220800 + 38400);
    assert_eq!(buf.samples()[220799 * 2], 0.);
    assert!((buf.samples()[220800 * 2] - 0.34).abs() < 1e-5);
    // At 1.1 s both scenes exist. The second speaker's sine crosses zero here.
    assert!((buf.samples()[52800 * 2] - 0.34).abs() < 0.001);
}

#[test]
fn clips_independent_mouths_before_and_after_shared_cut() {
    let d = TempDir::new("dialogue_cuts");
    for cut in [false, true] {
        let spec = dialogue_scene(&d, cut);
        let (tl, _) = load(&spec.to_string(), &d.0, &reg()).unwrap();
        let v = read_voice(&tl, &d.0, true).unwrap();
        assert_eq!(v.jump.is_some(), cut);
        let (report, sink) = assert_reads(3, || render(&tl, &d.0));
        let sink = sink.borrow();
        assert_eq!(report.frames as usize, sink.frames.len());
        for (us, expected) in [
            (700000, (true, false)),
            (1100000, (true, true)),
            (1500000, (false, true)),
            (4800000, (true, false)),
        ] {
            let out = v.jump.as_ref().map_or(us, |j| j.to_new(us));
            let f = &sink.frames[(out as f64 * 30. / 1e6).round() as usize];
            let speaking = |x| f.pixel(x, 10).unwrap() != RED;
            assert_eq!((speaking(12), speaking(44)), expected, "cut={cut} at {us}");
            let png = d.0.join("frame.png");
            assert_reads(3, || preview(&tl, &d.0, f.pts.as_secs_f64(), &png).unwrap());
            assert_eq!(f.data(), nz_image::load_image(&png).unwrap().data());
        }
        let dry = assert_reads(3, || dry_run(&tl, &d.0, &reg()).unwrap());
        assert_eq!(report.frames, dry.frames);
        if gpu_available() {
            let (g, frames) = render_with(
                &tl,
                &d.0,
                &RenderOptions {
                    backend: Backend::Gpu,
                    gpu: None,
                },
            )
            .unwrap();
            assert_eq!(g.backend, "gpu");
            for (fc, fg) in sink.frames.iter().zip(&frames.borrow().frames) {
                assert!(nz_core::compare(fc, fg).unwrap().within(2));
            }
        }
    }
}

#[test]
fn clips_reject_invalid_timing_ids_files_and_conflicts() {
    let d = TempDir::new("dialogue_errors");
    let spec = dialogue_scene(&d, false);
    for (path, value) in [
        ("/audio/clips/0/actor_id", json!("missing")),
        ("/audio/clips/0/start", json!(-1)),
        ("/audio/clips/0/start", json!(4.701)),
        ("/audio/clips/0/start", json!(1.299)),
        ("/audio/clips/0/file", json!("missing.wav")),
        ("/audio/clips", json!([])),
        ("/audio/clips/0", json!({"file":"a.wav","start":0})),
    ] {
        let mut bad = spec.clone();
        *bad.pointer_mut(path).unwrap() = value;
        assert!(load(&bad.to_string(), &d.0, &reg()).is_err(), "{bad}");
    }
    let mut bad = spec.clone();
    bad["audio"]["voice"] = json!("a.wav");
    assert!(parse(&bad.to_string(), &reg()).is_err());
    let mut bad = spec.clone();
    bad["animation"]["actors"][0]["lip_sync"] = json!({"start":0,"end":1,"mode":"energy"});
    assert!(parse(&bad.to_string(), &reg()).is_err());
    let mut adjacent = spec;
    adjacent["audio"]["clips"][0]["start"] = json!(1.3);
    load(&adjacent.to_string(), &d.0, &reg()).unwrap();
}

#[test]
fn clips_limit_overload_only_after_mixing() {
    let d = TempDir::new("dialogue_peak");
    let spec = dialogue_scene(&d, false);
    for file in ["a.wav", "b.wav"] {
        let data = vec![0.8; 38400];
        write_wav(
            d.0.join(file),
            &AudioBuffer::from_mono(&data),
            WavFormat::Float32,
        )
        .unwrap();
    }
    let (tl, warnings) = load(&spec.to_string(), &d.0, &reg()).unwrap();
    assert!(warnings.iter().any(|w| w.path == "audio.clips"));
    let v = read_voice(&tl, &d.0, true).unwrap();
    let buf = v.audio.unwrap();
    assert!(buf.peak() > 0.88 && buf.peak() < 0.892);
    assert!((buf.samples()[30000 * 2] - 0.8).abs() < 1e-5);
}

#[test]
fn cached_clips_keep_all_frames_samples_and_jump_map_after_edits() {
    let d = TempDir::new("cache_equivalence");
    let mut spec = dialogue_scene(&d, true);
    spec["scenes"] = json!([
        {"image":"red.png","duration":1.5},
        {"image":"half.png","duration":4.5,"transition_in":{"type":"fade","duration":0.5}}
    ]);
    for actor in spec["animation"]["actors"].as_array_mut().unwrap() {
        actor.as_object_mut().unwrap().remove("scene");
    }
    let cache = d.0.join("cache");
    let mut last_jump = None;
    let mut last_key = String::new();
    for (step, misses) in [2, 0, 1, 1, 0, 1, 0].into_iter().enumerate() {
        match step {
            0 => d.wav_pattern("b.wav", &[(0.55, true), (0.25, false)]),
            2 => d.wav_pattern("b.wav", &[(0.4, false), (0.4, true)]),
            3 => d.wav("b.wav", 1.9),
            4 => {
                spec["audio"]["clips"][2]["start"] = json!(1.1);
                spec["scenes"][1]["transition_in"]["duration"] = json!(0.35);
            }
            5 => {
                let path = cache.join("mouth-v1").join(format!("{last_key}.json"));
                std::fs::write(path, b"broken").unwrap();
            }
            _ => (),
        }
        let (mut tl, _) = load_assets(&spec.to_string(), &d.0, &reg()).unwrap();
        let fresh = read_voice(&tl, &d.0, true).unwrap();
        let (_, expected) = render(&tl, &d.0);
        if step == 3 {
            assert_ne!(last_jump, fresh.jump);
        }
        last_jump = fresh.jump.clone();
        tl.cache = Some(crate::cache::Session::new(&cache));
        let (report, actual) = render(&tl, &d.0);
        let stats = report.cache.unwrap();
        last_key = stats.records[0].key.clone();
        assert_eq!(
            (stats.misses, stats.hits),
            (misses, 3 - misses),
            "step {step}"
        );
        assert_eq!(stats.invalid, usize::from(step == 5));
        let warm = read_voice(&tl, &d.0, true).unwrap();
        assert_eq!(warm.jump, fresh.jump);
        assert_eq!(
            warm.audio.unwrap().samples(),
            fresh.audio.unwrap().samples()
        );
        let (a, b) = (actual.borrow(), expected.borrow());
        assert_eq!(a.frames.len(), b.frames.len());
        for (x, y) in a.frames.iter().zip(&b.frames) {
            assert_eq!(x.pts, y.pts);
            assert_eq!(x.data(), y.data());
        }
    }
}
