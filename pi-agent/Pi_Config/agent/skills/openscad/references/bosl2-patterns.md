# BOSL2 Extended Patterns, Fasteners & Vanilla Fallback

On-demand reference for multi-part BOSL2 assemblies, fastener masks, vanilla OpenSCAD fallbacks, and headless camera presets.

## 1. BOSL2 Library Verification & Fallback Check

Check for BOSL2 before emitting `include <BOSL2/std.scad>`. If absent, use the Vanilla OpenSCAD Fallback in Section 3.

```powershell
# Windows (PowerShell): check default Documents path or OPENSCADPATH
$bosl2Paths = @("$HOME\Documents\OpenSCAD\libraries\BOSL2\std.scad")
if ($env:OPENSCADPATH) {
    $bosl2Paths += ($env:OPENSCADPATH -split ';') | ForEach-Object { Join-Path $_ "BOSL2\std.scad" }
}
$hasBosl2 = ($bosl2Paths | Where-Object { Test-Path $_ }).Count -gt 0
Write-Output "BOSL2=$hasBosl2"
```

```bash
# Linux / macOS: check standard user library folders and OPENSCADPATH
test -f "${HOME}/.local/share/OpenSCAD/libraries/BOSL2/std.scad" \
  || test -f "${HOME}/Documents/OpenSCAD/libraries/BOSL2/std.scad" \
  && echo "BOSL2=true" || echo "BOSL2=false"
```

Note: When installing BOSL2 from a GitHub archive, rename `BOSL2-master` to `BOSL2` directly inside the `libraries` folder.

---

## 2. Full Parametric Sensor Mounting Bracket (BOSL2)

Uses `attach(..., overlap=0.5)` to fuse the upright wall and horizontal boss into a single manifold solid (`Simple: yes`, `Volumes: 2` in CGAL) with zero coplanar seams.

```openscad
// Parametric Sensor Mounting Bracket (Verified BOSL2 Architecture)
include <BOSL2/std.scad>

/* [Bracket Dimensions] */
base_w     = 40.0;
base_d     = 30.0;
base_h     = 4.0;
wall_h     = 28.0;
wall_t     = 3.5;

/* [Fasteners & Tolerances] */
hole_d     = 3.4;   // M3 slip fit (+0.4 mm clearance)
hole_inset = 7.0;
boss_od    = 10.0;
boss_id    = 4.5;
boss_h     = 6.0;

/* [Resolution Tuning] */
$fa = $preview ? 10 : 4;
$fs = $preview ? 1.0 : 0.25;

echo(bbox_mm=[base_w, base_d, base_h + wall_h], hole_d_mm=hole_d);

module sensor_bracket() {
    tag_scope() {
        diff() {
            // 1. Base plate with rounded vertical corners
            cuboid([base_w, base_d, base_h], rounding=3, edges="Z", anchor=BOTTOM) {

                // 2. Corner mounting holes via linear distributors
                tag("remove")
                    xcopies(base_w - 2 * hole_inset)
                        ycopies(base_d - 2 * hole_inset)
                            cyl(h=base_h + 1, d=hole_d);

                // 3. Upright wall fused into rear top edge with 0.5 mm overlap
                attach(TOP, BOTTOM, align=BACK, overlap=0.5)
                    cuboid([base_w, wall_t, wall_h], rounding=2, edges="Y") {

                        // 4. Horizontal sensor boss protruding from wall front face
                        attach(FRONT, BOTTOM, overlap=0.5)
                            cyl(d=boss_od, h=boss_h) {
                                tag("remove")
                                    cyl(d=boss_id, h=boss_h + wall_t + 2);
                            }
                    }
            }
        }
    }
}

sensor_bracket();
```

---

## 3. Vanilla OpenSCAD Fallback (No BOSL2 Installed)

When BOSL2 is unavailable, use built-in primitives with explicit `eps = 0.02` overshoot on every subtraction cutter and overlap on unions to prevent Z-fighting or disconnected shells.

```openscad
$fa = $preview ? 10 : 4;
$fs = $preview ? 1.0 : 0.25;

eps = 0.02;
base_w = 40; base_d = 30; base_h = 4;
hole_d = 3.4; inset = 7;

echo(plate_mm=[base_w, base_d, base_h], hole_d_mm=hole_d);

difference() {
    translate([-base_w / 2, -base_d / 2, 0])
        cube([base_w, base_d, base_h]);
    for (sx = [-1, 1], sy = [-1, 1])
        translate([sx * (base_w / 2 - inset), sy * (base_d / 2 - inset), -eps])
            cylinder(h=base_h + 2 * eps, d=hole_d);
}
```

---

## 4. Hardware Masks, Nut Traps & Bed Chamfers

BOSL2 `cuboid()` applies a single edge treatment (`rounding` or `chamfer`) per call. For bottom elephant's-foot chamfers, use `chamfer=0.6, edges=BOTTOM` on `cuboid()` or `chamfer1=0.6` on `cyl()`. `screw_hole()` from `BOSL2/screws.scad` automatically tags itself `"remove"` inside `diff()`.

```openscad
include <BOSL2/std.scad>
include <BOSL2/screws.scad>

$fa = $preview ? 10 : 4;
$fs = $preview ? 1.0 : 0.25;

// Counterbored M3 socket-head clearance hole + bottom inline nut trap
diff()
    cuboid([24, 24, 14], chamfer=0.6, edges=BOTTOM, anchor=BOTTOM) {
        attach(TOP)
            screw_hole("M3,12", head="socket", counterbore=true, anchor=TOP);
        attach(BOTTOM)
            nut_trap_inline(4, "M3", anchor=TOP);
    }

// Rotary bolt circle on a bottom-chamfered flange
right(35)
    diff()
        cyl(h=10, d=24, chamfer1=0.6, anchor=BOTTOM)
            tag("remove")
                zrot_copies(n=6, r=8)
                    cyl(h=12, d=3.2);
```

---

## 5. Multi-View Camera Presets & CLI Compatibility

Always combine `--camera=0,0,0,RX,RY,RZ,0` with `--autocenter --viewall` so OpenSCAD frames models of any bounding-box size without manual distance tuning.

| View Angle | CLI Flags | Inspection Purpose |
| :--- | :--- | :--- |
| **Isometric** | `--camera=0,0,0,55,0,25,0 --autocenter --viewall` | Overall 3D form, overhangs, boss orientation. |
| **Top Ortho** | `--projection=o --camera=0,0,0,0,0,0,0 --autocenter --viewall` | Hole symmetry, wall thickness, XY clearances. |
| **Front Ortho** | `--projection=o --camera=0,0,0,90,0,0,0 --autocenter --viewall` | Z heights, vertical alignment, bottom bed contact. |
| **Right Ortho** | `--projection=o --camera=0,0,0,90,0,90,0 --autocenter --viewall` | Wall-to-boss junctions, overhang angles. |

### OpenSCAD Stable (2021.01) vs Nightly (2024+) Flags

- **Both versions:** `--hardwarnings`, `--autocenter`, `--viewall`, `--projection=o`, `--camera=...`, `--imgsize=1024,768`, `--colorscheme="Tomorrow Night"`, `--view=axes,scales`, `--render`, `-o FILE.png`, `-o FILE.3mf`, `-o FILE.stl`.
- **Nightly (2024+) only:** `--backend=manifold` (fast parallel mesh booleans) and `--summary=all` (bounding-box, manifold, area, and timing metrics). Passing either flag to OpenSCAD 2021.01 exits `1` with an unrecognized-option error.
