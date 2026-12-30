// SPDX-License-Identifier: GPL-3.0-or-later
use rustremesher::progress::Progress;
use rustremesher::settings::{self, Settings};
use rustremesher::topology::{self, Stats};
use rustremesher::{read_mesh, run, write_mesh, ERR_INTERNAL, ERR_MESH, ERR_READ, ERR_SETTINGS, ERR_WRITE};
use std::path::{Path, PathBuf};
use std::process::ExitCode;

mod memory;

#[global_allocator]
static ALLOCATOR: memory::Counting = memory::Counting;

/// Exit code and progress code when the memory limit is reached.
const ERR_MEMORY: i32 = 6;

fn guard_memory(asked_mb: usize, progress: Progress) {
    memory::enforce(memory::limit_bytes(asked_mb), move |used, limit| {
        let text = format!(
            "Sin memoria: el engine llegó a {} MB (límite {} MB). Baja el número de cuads o la densidad pintada, o sube 'Memoria máxima' en las preferencias.",
            used >> 20,
            limit >> 20
        );
        eprintln!("error: {text}");
        progress.error(ERR_MEMORY, &text);
        std::process::exit(ERR_MEMORY);
    });
}

const USAGE: &str = "\
rustremesher - quad remesher engine

USAGE:
  rustremesher -s <settings.txt>        remesh as described by the settings file
  rustremesher --remesh <in> <out> [quads]  remesh a mesh file to the given number of quads (default 5000)
  rustremesher --info <mesh>            print mesh statistics
  rustremesher --convert <in> <out>     convert between .obj and the binary format (debugging)
  rustremesher --proxy <in> <out> [quads]  write the proxy triangle mesh for a target quad count (debugging)
  rustremesher --field <in> <out> [quads]  write the cross field as thin quads over the proxy (debugging)
  rustremesher --version

Meshes ending in .obj are OBJ; any other extension is the binary format (FORMAT.md).";

fn print_stats(label: &str, s: &Stats) {
    println!(
        "{label}: {} vertices, {} faces ({} quads, {} tris, {} n-gons), {} edges, {} boundary, {} non-manifold, \
         {} flipped, {} components, euler {}",
        s.vertices, s.faces, s.quads, s.triangles, s.ngons, s.edges, s.boundary_edges, s.non_manifold_edges,
        s.inconsistent_edges, s.components, s.euler
    );
}

fn print_report(report: &rustremesher::RunReport) {
    print_stats("input ", &report.input);
    println!(
        "cleaned: {} degenerate faces and {} unused vertices removed",
        report.cleaned.dropped_faces, report.cleaned.dropped_vertices
    );
    for (i, p) in report.pieces.iter().enumerate() {
        match &p.error {
            None => println!(
                "piece {}: {} triangles -> {} quads (wanted {}), {} leftover triangles, {} singularities, {} flipped in the map",
                i + 1, p.source_triangles, p.quads, p.want_quads, p.triangles, p.singularities, p.flipped
            ),
            Some(why) => println!("piece {}: {} triangles kept as they were: {why}", i + 1, p.source_triangles),
        }
    }
    print_stats("output", &report.output);
    let q = &report.quality;
    println!(
        "quality: {} poles (valence 3: {}, 5: {}, 6+: {}), {} boundary vertices, corner angles off 90 by {:.1} deg on average ({:.1} at the 99th percentile)",
        q.poles, q.valence[3], q.valence[5], q.valence[6] + q.valence[7], q.boundary_vertices, q.angle_deviation, q.angle_deviation_p99
    );
}

fn cmd_remesh_file(input: &Path, output: &Path, quads: Option<&str>) -> u8 {
    let started = std::time::Instant::now();
    let mut settings = Settings { file_in: input.to_path_buf(), file_out: output.to_path_buf(), ..Default::default() };
    if let Some(q) = quads {
        match q.parse::<u32>() {
            Ok(n) if n >= 1 => settings.target_quad_count = n,
            _ => {
                eprintln!("quads must be a whole number >= 1");
                return ERR_SETTINGS as u8;
            }
        }
    }
    guard_memory(settings.max_memory_mb, Progress::new(None));
    match run(&settings, &Progress::new(None)) {
        Ok(report) => {
            print_report(&report);
            println!("took {:.3} s", started.elapsed().as_secs_f64());
            0
        }
        Err(e) => {
            eprintln!("error: {}", e.message);
            e.code as u8
        }
    }
}

fn cmd_remesh(settings_path: &Path) -> u8 {
    let pairs = match settings::read_pairs(settings_path) {
        Ok(p) => p,
        Err(e) => {
            eprintln!("settings: {e}");
            return ERR_SETTINGS as u8;
        }
    };
    // Even if the settings are invalid we can still tell the addon through the progress file.
    let progress_path = pairs.iter().find(|(k, _)| k == "ProgressFile").map(|(_, v)| PathBuf::from(v));
    let progress = Progress::new(progress_path);
    let settings = match Settings::from_pairs(&pairs) {
        Ok(s) => s,
        Err(e) => {
            eprintln!("settings: {e}");
            progress.error(ERR_SETTINGS, &format!("Invalid settings: {e}"));
            return ERR_SETTINGS as u8;
        }
    };

    guard_memory(settings.max_memory_mb, Progress::new(settings.progress_file.clone()));
    let result = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| run(&settings, &progress)));
    match result {
        Ok(Ok(report)) => {
            print_report(&report);
            0
        }
        Ok(Err(e)) => {
            eprintln!("error: {}", e.message);
            progress.error(e.code, &e.message);
            e.code as u8
        }
        Err(_) => {
            progress.error(ERR_INTERNAL, "Internal engine failure");
            ERR_INTERNAL as u8
        }
    }
}

fn cmd_info(path: &Path) -> u8 {
    let mesh = match read_mesh(path) {
        Ok(m) => m,
        Err(e) => {
            eprintln!("{e}");
            return ERR_READ as u8;
        }
    };
    if let Err(e) = mesh.validate() {
        eprintln!("invalid mesh: {e}");
        return ERR_MESH as u8;
    }
    print_stats("mesh", &topology::analyze(&mesh));
    println!(
        "attributes: colors={} materials={} hard edges={} guides={}",
        mesh.attrs.colors.is_some(),
        mesh.attrs.materials.is_some(),
        mesh.attrs.sharp_edges.len(),
        mesh.attrs.guides.len()
    );
    0
}

fn cmd_convert(input: &Path, output: &Path) -> u8 {
    let mesh = match read_mesh(input) {
        Ok(m) => m,
        Err(e) => {
            eprintln!("{e}");
            return ERR_READ as u8;
        }
    };
    // Converting to the binary format yields an *input* file (RRMI0001) so it can be fed to the engine.
    let res = if output.extension().is_some_and(|e| e.eq_ignore_ascii_case("obj")) {
        write_mesh(output, &mesh)
    } else {
        rustremesher::io_bin::write_file(output, &mesh, rustremesher::io_bin::MAGIC_IN)
    };
    match res {
        Ok(()) => 0,
        Err(e) => {
            eprintln!("{}: {e}", output.display());
            ERR_WRITE as u8
        }
    }
}

fn cmd_proxy(input: &Path, output: &Path, quads: Option<&str>) -> u8 {
    let started = std::time::Instant::now();
    let mut mesh = match read_mesh(input) {
        Ok(m) => m,
        Err(e) => {
            eprintln!("{e}");
            return ERR_READ as u8;
        }
    };
    if let Err(e) = mesh.validate() {
        eprintln!("invalid mesh: {e}");
        return ERR_MESH as u8;
    }
    mesh.clean();
    let mut settings = Settings::default();
    if let Some(q) = quads {
        match q.parse::<u32>() {
            Ok(n) if n >= 1 => settings.target_quad_count = n,
            _ => {
                eprintln!("quads must be a whole number >= 1");
                return ERR_SETTINGS as u8;
            }
        }
    }
    let (proxy, info) = match rustremesher::make_proxy(&mesh, &settings) {
        Ok(r) => r,
        Err(e) => {
            eprintln!("error: {}", e.message);
            return e.code as u8;
        }
    };
    println!(
        "source {} triangles, area {:.4}; quad edge {:.5}, proxy edge {:.5}; {} feature segments ({} hard edges)",
        info.source_triangles, info.area, info.quad_edge, info.proxy_edge, info.feature_segments, info.hard_edges
    );
    print_stats("proxy", &topology::analyze(&proxy.to_mesh()));
    let q = proxy.quality(info.proxy_edge);
    println!(
        "quality: mean edge {:.2} x wanted, {:.0}% regular vertices, smallest angle {:.1} deg, {:.2}% triangles under 20 deg",
        q.mean_edge, 100.0 * q.regular_vertices, q.min_angle, 100.0 * q.thin_triangles
    );
    println!("took {:.3} s", started.elapsed().as_secs_f64());
    match write_mesh(output, &proxy.to_mesh()) {
        Ok(()) => 0,
        Err(e) => {
            eprintln!("{}: {e}", output.display());
            ERR_WRITE as u8
        }
    }
}

fn cmd_field(input: &Path, output: &Path, quads: Option<&str>) -> u8 {
    let started = std::time::Instant::now();
    let mut mesh = match read_mesh(input) {
        Ok(m) => m,
        Err(e) => {
            eprintln!("{e}");
            return ERR_READ as u8;
        }
    };
    if let Err(e) = mesh.validate() {
        eprintln!("invalid mesh: {e}");
        return ERR_MESH as u8;
    }
    mesh.clean();
    let mut settings = Settings::default();
    if let Some(q) = quads {
        match q.parse::<u32>() {
            Ok(n) if n >= 1 => settings.target_quad_count = n,
            _ => {
                eprintln!("quads must be a whole number >= 1");
                return ERR_SETTINGS as u8;
            }
        }
    }
    let report = match rustremesher::make_field(&mesh, &settings, &|| false) {
        Ok(Some(r)) => r,
        Ok(None) => return ERR_INTERNAL as u8,
        Err(e) => {
            eprintln!("error: {}", e.message);
            return e.code as u8;
        }
    };
    let f = &report.field;
    let (plus, minus) = (
        f.vertex_index.iter().filter(|&&q| q > 0).count(),
        f.vertex_index.iter().filter(|&&q| q < 0).count(),
    );
    println!(
        "proxy {} triangles; cross field: {} singularities ({plus} positive, {minus} negative), index sum {}",
        report.proxy.triangles(),
        f.singularities,
        f.vertex_index.iter().map(|&q| q as i32).sum::<i32>()
    );
    let q = report.proxy.quality(report.info.proxy_edge);
    println!(
        "proxy quality: mean edge {:.2} x wanted, {:.0}% regular vertices, smallest angle {:.1} deg, {:.2}% triangles under 20 deg",
        q.mean_edge, 100.0 * q.regular_vertices, q.min_angle, 100.0 * q.thin_triangles
    );
    println!("took {:.3} s", started.elapsed().as_secs_f64());
    let edge = report.info.proxy_edge;
    let debug = rustremesher::field::field_debug_mesh(&report.proxy, &report.frames, &report.field, 0.4 * edge, 0.04 * edge);
    match write_mesh(output, &debug) {
        Ok(()) => 0,
        Err(e) => {
            eprintln!("{}: {e}", output.display());
            ERR_WRITE as u8
        }
    }
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let code = match args.iter().map(String::as_str).collect::<Vec<_>>().as_slice() {
        ["-s", file] => cmd_remesh(Path::new(file)),
        ["--info", file] => cmd_info(Path::new(file)),
        ["--remesh", a, b] => cmd_remesh_file(Path::new(a), Path::new(b), None),
        ["--remesh", a, b, q] => cmd_remesh_file(Path::new(a), Path::new(b), Some(q)),
        ["--convert", a, b] => cmd_convert(Path::new(a), Path::new(b)),
        ["--proxy", a, b] => cmd_proxy(Path::new(a), Path::new(b), None),
        ["--proxy", a, b, q] => cmd_proxy(Path::new(a), Path::new(b), Some(q)),
        ["--field", a, b] => cmd_field(Path::new(a), Path::new(b), None),
        ["--field", a, b, q] => cmd_field(Path::new(a), Path::new(b), Some(q)),
        ["--version"] => {
            println!("rustremesher {}", rustremesher::VERSION);
            0
        }
        ["--help"] | ["-h"] => {
            println!("{USAGE}");
            0
        }
        _ => {
            eprintln!("{USAGE}");
            ERR_SETTINGS as u8
        }
    };
    ExitCode::from(code)
}
