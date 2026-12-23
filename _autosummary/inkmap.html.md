# inkmap

inkmap – per-pixel foreground coverage for photographed marks.

Given a photograph of a printed mark and a *model* of its shape, say for every pixel
how much of it is foreground (the mark) and how much is background (the substrate) –
as a continuous fraction, not a boolean.

The model is the seam. QR symbols, barcodes, printed letters and arbitrary artwork all
go through one pipeline, because all a model has to do is answer “is this point, in my
own coordinate system, foreground?”:

```default
import inkmap
from inkmap import models

inkmap.find(photo)                                        # auto-detect QR/barcode
inkmap.find(photo, model=models.text_model("ABC"), quad=q)  # a printed word
inkmap.find(photo, model=models.RasterModel(art), quad=q)   # anything you can draw
```

The simplest call:

```default
coverage = inkmap.foreground(photo)   # (H, W) float32 in [0, 1]
```

With geometry:

```default
ink = inkmap.find(photo)              # an InkMap, or None
ink.placement.quad                    # (4, 2) corners -- a quadrilateral, not a
                                      # rectangle: perspective is expected
ink.coverage                          # (H, W) float32 area coverage
ink.region                            # OUTSIDE / MARGIN / BACKGROUND / FOREGROUND
ink.weight                            # (H, W) float32 safe-to-measure weighting
```

Measuring:

```default
mask = inkmap.measurement_mask(ink)   # pure pixels, eroded clear of edges
result = inkmap.measure(photo, ink)
result.contrast                       # foreground minus background, linearised
result.measurability.ok               # False if the image cannot support this
```

## Terminology

The two classes are **foreground** and **background**, never dark and light: dark/light
describe appearance, and appearance inverts (white-on-black print, reflectance-reversed
symbols, inverted imaging), so an appearance name would mean the mark in one image and
the substrate in the next. [`Polarity`](#inkmap.Polarity) carries that mapping explicitly. The
continuous value is **coverage**, after ISO 12647-2:2013 3.1 *area coverage*. See
`docs/terminology.md`.

### Functions

| [`foreground`](#inkmap.foreground)(image, \*\*kwargs)                      | Foreground coverage of the largest mark, `(H, W) float32` in `[0, 1]`.                                                                                                                                                                                                                                                                                         |
|-----------------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`find`](#inkmap.find)(image, \*\*kwargs)                            | The largest mark in `image`, or `None`.                                                                                                                                                                                                                                                                                                                        |
| [`find_all`](#inkmap.find_all)(image, \*[, model, quad, locators, ...])  | Find every mark in `image` and compute its foreground coverage.                                                                                                                                                                                                                                                                                                |
| [`place`](#inkmap.place)(model, quad, \*[, ...])                      | Place a model at a known quadrilateral -- the universal escape hatch.                                                                                                                                                                                                                                                                                          |
| [`measure`](#inkmap.measure)(image, ink_map, \*[, linearize, ...])      | Aggregate `image` over the safe foreground and background pixels of `ink_map`.                                                                                                                                                                                                                                                                                 |
| [`measurement_mask`](#inkmap.measurement_mask)(ink_map, \*[, kind, purity, ...]) | Pixels safe to measure: geometrically pure, then eroded clear of edges.                                                                                                                                                                                                                                                                                        |
| [`measurability`](#inkmap.measurability)(ink_map, \*[, min_pixels])           | Judge whether a foreground/background measurement can be trusted here.                                                                                                                                                                                                                                                                                         |
| [`srgb_to_linear`](#inkmap.srgb_to_linear)(image)                              | Undo the sRGB transfer function, returning float in `[0, 1]`.                                                                                                                                                                                                                                                                                                  |
| [`coverage_map`](#inkmap.coverage_map)(model, transform, image_shape, \*)    | Area fraction of each pixel covered by the model's foreground, in `[0, 1]`.                                                                                                                                                                                                                                                                                    |
| [`observed_coverage`](#inkmap.observed_coverage)(gray, placement, \*[, ...])      | Apparent coverage read from the photograph itself (Murray-Davies).                                                                                                                                                                                                                                                                                             |
| [`confidence`](#inkmap.confidence)(gray, placement, coverage, \*[, ...])   | How much to trust the coverage value at each pixel, in `[0, 1]`.                                                                                                                                                                                                                                                                                               |
| [`measurement_weight`](#inkmap.measurement_weight)(coverage, \*[, ...])            | Blur-aware weight in `[0, 1]`: how safe each pixel is to *measure*.                                                                                                                                                                                                                                                                                            |
| [`refine_placement`](#inkmap.refine_placement)(gray, placement)                  | `placement` with its transform refined to sub-pixel accuracy (ECC on `gray`), as `analyze()` does before measuring; the original transform is kept when the refinement fails or scores below [`config.ECC_MIN_CORRELATION`](inkmap.config.html.md#inkmap.config.ECC_MIN_CORRELATION) (`refined` says which, `score` is the correlation). |
| [`find_square_marks`](#inkmap.find_square_marks)(gray, \*[, min_side_px, ...])    | Every solid or nested square mark in `gray` (2-D, 0-255 scale), largest first.                                                                                                                                                                                                                                                                                 |
| [`locate_patch`](#inkmap.locate_patch)(image, \*[, seed, seed_share, ...])   | The uniform patch at `seed`, and the ring of substrate just outside it.                                                                                                                                                                                                                                                                                        |

### Classes

| [`InkMap`](#inkmap.InkMap)(coverage, region, placement[, ...])        | Per-pixel foreground coverage for one placement, plus the geometry it came from.   |
|----------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------|
| [`Placement`](#inkmap.Placement)(model, transform, quad[, locator, ...]) | A located instance of a model: which shape, and where it sits in the image.        |
| [`Region`](#inkmap.Region)(\*values)                                  | Four-way pixel classification.                                                     |
| [`Polarity`](#inkmap.Polarity)(\*values)                                | Which apparent-brightness state the foreground corresponds to.                     |
| [`Model`](#inkmap.Model)(\*args, \*\*kwargs)                         | The shape of a mark, in its own coordinate system.                                 |
| [`Measurement`](#inkmap.Measurement)(foreground_mean, foreground_std, ...) | Aggregated signal over foreground and background, with its validity attached.      |
| [`Measurability`](#inkmap.Measurability)(ok, pixels_per_feature, ...[, ...]) | Whether a trustworthy measurement is possible on this image at all.                |
| [`SquareMark`](#inkmap.SquareMark)(centre, corners, side_px[, ...])       | One square mark found in an image.                                                 |
| [`PatchRegions`](#inkmap.PatchRegions)(patch, substrate, region, quad, ok)  | A located patch: masks over the frame, its geometry, and how far to trust them.    |

### *class* inkmap.InkMap(coverage, region, placement, polarity=Polarity.FOREGROUND_IS_DARK, weight=None, blur_sigma=None, metadata=dict())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Per-pixel foreground coverage for one placement, plus the geometry it came from.

`coverage` is *geometric* area coverage: the fraction of each pixel’s area lying
under foreground. It is not an optical/reflectance-derived coverage (which lateral
light scattering in the substrate inflates – the Murray-Davies/Yule-Nielsen
effect), and it is not a probability. See [`confidence()`](#inkmap.confidence) for that.

#### background_mask(`*`, threshold=0.5)

Bare-substrate pixels within the mark’s footprint (not the margin).

* **Return type:**
  `ndarray`

#### blur_sigma *: [float](https://docs.python.org/3/builtins/functions.html#float) | [None](https://docs.python.org/3/builtins/constants.html#None)* *= None*

Estimated image blur (px). `nan` means estimation failed – typically because
the modelled shape and the photograph do not correspond.

#### coverage *: ndarray*

(H, W) float32 in [0, 1]. Zero outside the mark.

#### foreground_mask(`*`, threshold=0.5)

Boolean foreground mask by thresholding coverage. Fine for display and
labelling; for anything photometric use [`inkmap.measurement_mask()`](#inkmap.measurement_mask)
instead, which accounts for blur.

* **Return type:**
  `ndarray`

#### inside_mask(`*`, margin=False)

Every pixel within the mark’s footprint. With `margin=True`, include the
clear surround as well.

* **Return type:**
  `ndarray`

#### margin_mask()

The clear surround – an alternative reference region.

* **Return type:**
  `ndarray`

#### region *: ndarray*

(H, W) uint8 of [`Region`](#inkmap.Region) values.

#### weight *: ndarray | [None](https://docs.python.org/3/builtins/constants.html#None)* *= None*

(H, W) float32 in [0, 1] – the blur-aware measurement weight, and the **only**
channel that should gate a physical measurement. Coverage is geometric and ignores
the point spread function; confidence is epistemic and says nothing about
partial-area contamination. See [`inkmap.coverage.measurement_weight()`](inkmap.coverage.html.md#inkmap.coverage.measurement_weight).

### *class* inkmap.Measurability(ok, pixels_per_feature, blur_sigma, resolution_ratio, n_foreground_pixels, n_background_pixels, reasons=())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Whether a trustworthy measurement is possible on this image at all.

#### resolution_ratio *: [float](https://docs.python.org/3/builtins/functions.html#float)*

`pixels_per_feature / blur_sigma`. Below ~6 the blur is wide relative to the
mark’s smallest feature and no erosion leaves uncontaminated pixels.

### *class* inkmap.Measurement(foreground_mean, foreground_std, foreground_median, background_mean, background_std, background_median, n_foreground, n_background, measurability=None, metadata=dict())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Aggregated signal over foreground and background, with its validity attached.

`measurability` is carried along deliberately: a caller that ignores it has to do
so explicitly.

#### *property* contrast *: [float](https://docs.python.org/3/builtins/functions.html#float)*

Foreground minus background.

#### *property* ratio *: [float](https://docs.python.org/3/builtins/functions.html#float)*

Foreground over background; `nan` when the background reads zero.

#### *property* snr *: [float](https://docs.python.org/3/builtins/functions.html#float)*

Contrast over the pooled standard deviation.

### *class* inkmap.Model(\*args, \*\*kwargs)

Bases: [`Protocol`](https://docs.python.org/3/library/typing.html#typing.Protocol)

The shape of a mark, in its own coordinate system.

Implement this – or just duck-type it – to teach the package a new kind of mark.
Two members are required; `render()` has a working default in
`BaseModel`.

#### *property* extent *: [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[float](https://docs.python.org/3/builtins/functions.html#float), [float](https://docs.python.org/3/builtins/functions.html#float)]*

`(width, height)` of model space, in the model’s natural units.

#### *property* feature_size *: [float](https://docs.python.org/3/builtins/functions.html#float)*

Size of the smallest feature that must be resolved, in model units.

A model unit is not a feature. A QR module *is* the smallest feature, so its
feature size is 1. But a glyph rendered onto a 512-cell raster has strokes tens
of cells wide, and a model unit there is far smaller than anything that must be
resolved. Whether an image can support a measurement depends on pixels per
*feature*, not pixels per unit, so this is what makes that judgement portable
across model kinds.

`BaseModel` estimates it from the rendered shape; grid models override
it with the exact value.

#### occupancy(u, v)

Foreground indicator at model coordinates `(u, v)`.

`u` and `v` are float arrays of any matching shape. Returns an array of the
same shape, boolean or float in `[0, 1]`. Points outside [`extent`](#inkmap.Model.extent) must
return 0 – callers rely on that to bound the mark.

Must be vectorised: it is called with millions of points.

* **Return type:**
  `ndarray`

### *class* inkmap.PatchRegions(patch, substrate, region, quad, ok, notes=(), seed_lab=(nan, nan, nan), threshold_delta_e=nan, area_share=0.0, rectangularity=0.0, touches_border=False, hole_share=0.0, outline_deviation_px=nan, substrate_px=0, ring_px=(0.0, 0.0))

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

A located patch: masks over the frame, its geometry, and how far to trust them.

`patch` is the interior, eroded clear of the edge; `substrate` a ring of bare
substrate just outside; `region` the whole patch, uneroded. `quad` is the
patch’s corners, clockwise as seen on screen from the one nearest the image’s
top-left, to a fraction of a pixel when its sides could be fitted (`None` if no
region was found). `ok` is `not notes`.

The rest say why: `seed_lab` the patch colour, `threshold_delta_e` the split
used, `area_share` of the frame, `rectangularity` (region over fitted quad),
`outline_deviation_px` (95th percentile of the outline’s distance from the
fitted sides), `hole_share` (share of the interior not the patch’s colour),
`substrate_px`, and `ring_px` (the ring’s inner and outer distance).

#### *property* placement *: [Placement](inkmap.types.html.md#inkmap.types.Placement) | [None](https://docs.python.org/3/builtins/constants.html#None)*

The patch and its substrate ring as a placement, or `None` without a quad.

The model is the patch as foreground inside a border of background as wide as
the substrate ring’s outer edge, in units of about one pixel. So
`inkmap.analyze()` and [`inkmap.measure()`](#inkmap.measure) treat the patch as any other
mark, and `measure` compares the patch with the substrate round it. The
placement’s `quad` is that bordered model’s, not the patch’s: the patch’s own
corners are `quad`. `measure` averages the whole border, background
and all, where `substrate` keeps only its paper-like pixels: on a thin
paper border, measure with `substrate` instead.

### *class* inkmap.Placement(model, transform, quad, locator='', payload=None, refined=False, score=None, metadata=dict())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

A located instance of a model: which shape, and where it sits in the image.

`transform` is the bridge the whole package is built on – a 3x3 homography from
*model space* (the model’s own units, origin at its top-left) to image pixels. The
quad is just its image under that transform, kept for convenience.

#### locator *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= ''*

Which locator strategy produced this.

#### payload *: [str](https://docs.python.org/3/builtins/stdtypes.html#str) | [None](https://docs.python.org/3/builtins/constants.html#None)* *= None*

Decoded content, when the locator happened to decode something. Never required:
decoding is not the point, and a barely-deposited mark may locate but not decode.

#### *property* pixels_per_feature *: [float](https://docs.python.org/3/builtins/functions.html#float)*

Image pixels across the model’s smallest feature.

**This** is the resolution figure that governs whether a trustworthy
measurement is possible – not [`pixels_per_unit`](#inkmap.Placement.pixels_per_unit). A model unit is not a
feature: a QR module is both, but a glyph rendered onto a 512-cell raster has
strokes tens of cells wide, so pixels-per-unit there would understate the real
resolution by that factor and declare every image unmeasurable.

#### *property* pixels_per_unit *: [float](https://docs.python.org/3/builtins/functions.html#float)*

Image pixels per model unit.

For a QR symbol a “unit” is one module; for a barcode, one narrow bar; for a
raster model, one raster cell. Use [`pixels_per_feature`](#inkmap.Placement.pixels_per_feature) to reason about
whether the image resolves the mark.

#### quad *: ndarray*

(4, 2) float32 image-space corners of the model’s extent, in the *model’s* own
order (its top-left first), not re-sorted into image order. Re-sorting by
coordinate sum/difference – a common idiom – silently mislabels corners once the
mark is rotated past 45 degrees, which rotates the model and corrupts every derived
mask while leaving it looking plausible.

#### score *: [float](https://docs.python.org/3/builtins/functions.html#float) | [None](https://docs.python.org/3/builtins/constants.html#None)* *= None*

Alignment score from refinement, if it ran. A proxy for geometric fit quality.

#### transform *: ndarray*

(3, 3) float64, model coordinates -> image pixels.

#### *property* units_per_pixel *: [float](https://docs.python.org/3/builtins/functions.html#float)*

Model units spanned by one image pixel, averaged over the two axes.

### *class* inkmap.Polarity(\*values)

Bases: [`IntEnum`](https://docs.python.org/3/library/enum.html#enum.IntEnum)

Which apparent-brightness state the foreground corresponds to.

Carried explicitly so that no appearance word ever has to stand in for a physical
class. Flipping this is the supported way to handle inverted print and inverted
imaging, rather than inverting masks at the call site.

#### FOREGROUND_IS_DARK *= 0*

ink absorbs, so the mark reads darker than the substrate.

* **Type:**
  The usual case

#### FOREGROUND_IS_LIGHT *= 1*

the mark reads brighter than the substrate.

* **Type:**
  Reversed

### *class* inkmap.Region(\*values)

Bases: [`IntEnum`](https://docs.python.org/3/library/enum.html#enum.IntEnum)

Four-way pixel classification.

Not a matting *trimap*: a trimap’s third class is “unknown/undecided”, whereas
every class here is a decided statement about location.

#### BACKGROUND *= 2*

Bare substrate within the mark’s footprint.

#### FOREGROUND *= 3*

The mark itself – printed ink, toner, engraving, whatever laid it down.

#### MARGIN *= 1*

The clear surround a mark is specified to have – a QR quiet zone, a barcode
light margin, the whitespace around a glyph. Guaranteed background, contiguous, and
free of edge effects from neighbouring foreground, which often makes it a better
reference region than the background *inside* the mark.

#### OUTSIDE *= 0*

Outside the mark and its margin.

### *class* inkmap.SquareMark(centre, corners, side_px, rings=(), sigma_px=nan, centres=())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One square mark found in an image. Coordinates are pixels, `(x, y)`.

`corners` are the outer square’s, clockwise as seen on screen, starting from the
one nearest the image’s top-left. A square has no intrinsic first corner, so that
order is a convention, not an identification. `rings` is the side of each nested
square as a fraction of the outer one, outermost first (empty for a solid mark).
`centres` are the outer square’s centre followed by each nested square’s, each
where that square’s diagonals cross; `centre` is their mean weighted by side,
which for a solid mark is the outer square’s own.

#### ring_error(expected)

Largest difference between these ring ratios and `expected`; inf if unlike.

```pycon
>>> SquareMark((0, 0), np.zeros((4, 2)), 10.0, rings=(0.7, 0.4)).ring_error(
...     QR_FINDER_RINGS
... )
0.028...
>>> SquareMark((0, 0), np.zeros((4, 2)), 10.0).ring_error(BULLSEYE_RINGS)
inf
```

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)

### inkmap.confidence(gray, placement, coverage, `*`, polarity=Polarity.FOREGROUND_IS_DARK)

How much to trust the coverage value at each pixel, in `[0, 1]`.

Distinct from coverage. Three things erode it, combined multiplicatively:

* **Model/image disagreement** – where the observed value contradicts the modelled
  coverage, one of them is wrong. This is what catches foreground that failed to
  print, a torn label, or a mis-fitted transform.
* **Clipping** – saturated or crushed pixels carry no photometric information.
* **Edge proximity** – mixed pixels are inherently less certain, and their value
  depends on sub-pixel geometry known only to ~0.5 px.

* **Return type:**
  `ndarray`

### inkmap.coverage_map(model, transform, image_shape, `*`, samples=8)

Area fraction of each pixel covered by the model’s foreground, in `[0, 1]`.

Each pixel is probed at `samples**2` sub-positions on a regular grid at sub-pixel
centres; each probe is back-projected into model coordinates and passed to
[`Model.occupancy()`](#inkmap.Model.occupancy). The mean is the covered area fraction – ordinary
supersampled area coverage, the same quantity a renderer’s anti-aliasing computes.

Values are quantised to `1/samples**2`, so `samples` sets the accuracy floor.
Only the model’s bounding box is evaluated, so a mark occupying 2% of a 12 MP photo
costs 2% of the work.

* **Return type:**
  `ndarray`

### inkmap.find(image, \*\*kwargs)

The largest mark in `image`, or `None`. See [`find_all()`](#inkmap.find_all).

* **Return type:**
  [`InkMap`](inkmap.types.html.md#inkmap.types.InkMap) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### inkmap.find_all(image, `*`, model=None, quad=None, locators=('qr_zxing', 'qr_aruco', 'qr_opencv', 'barcode_zxing'), locate_scale=None, \*\*kwargs)

Find every mark in `image` and compute its foreground coverage.

With `model` and `quad`, skips detection entirely and analyses that one
placement – the path for marks no detector knows about. With neither, runs the
locator cascade (QR and linear barcodes out of the box).

`refine` (default on) aligns the rendered model to the photograph, pinning the
transform to sub-pixel accuracy; it is far more accurate than locator corners alone
and costs a few milliseconds.

`source` picks where coverage comes from: `"modelled"` (default) computes it
from the model – exact and lighting-independent, answering “where should the
foreground be”. `"observed"` reads it from the photograph, answering “where is
the foreground actually”, and so is the one that can see a printing defect.

`locate_scale` (e.g. `0.5`) locates on a downscaled copy of the frame and maps
the placements back – several times faster on large photographs, with refinement
restoring sub-pixel geometry. Codes need about 4 px per module *after* downscaling
(`config.MIN_COARSE_PIXELS_PER_FEATURE`); those below are re-located at full
resolution. `None` (default) locates at full resolution. See
[`inkmap.locate.locate()`](inkmap.locate.html.md#inkmap.locate.locate) (its `scale`). Ignored when `model`/`quad` are given.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`InkMap`](inkmap.types.html.md#inkmap.types.InkMap)]

### inkmap.find_square_marks(gray, `*`, min_side_px=8.0, max_side_share=0.1, polarity=Polarity.FOREGROUND_IS_DARK, dark_share=0.72, min_contrast=6.0, local_window_share=0.12)

Every solid or nested square mark in `gray` (2-D, 0-255 scale), largest first.

A mark’s outer square must be at least `min_side_px` on a side and at most
`max_side_share` of the frame’s shorter side. Nested marks report their ring
ratios; solid marks report none. `polarity` says whether the marks read darker
than the substrate (the usual case) or brighter.

The foreground is binarised relative to the local mean brightness: a pixel is
foreground when it is darker than `dark_share` of the mean over a window
`local_window_share` of the frame’s shorter side, and darker by at least
`min_contrast` grey levels. The window is widened to stay wider than the largest
mark looked for, since a mark wider than it is hollowed by its own ink.

Anything square is a candidate: a QR symbol’s clusters of data modules and some
printed glyphs come back as solid marks too. Telling the registration marks from
them, by size, ring ratio and layout, is the caller’s.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`SquareMark`](inkmap.locate.marks.html.md#inkmap.locate.marks.SquareMark)]

### inkmap.foreground(image, \*\*kwargs)

Foreground coverage of the largest mark, `(H, W) float32` in `[0, 1]`.

All-zero if nothing is found – the one-liner never raises on a miss, so it can be
mapped over a directory. Use [`find()`](#inkmap.find) to tell “no mark” from “a mark with no
foreground”.

* **Return type:**
  `ndarray`

### inkmap.locate_patch(image, `*`, seed='centre', seed_share=0.04, min_delta_e=4.0, max_delta_e=25.0, edge_margin_share=0.08, ring_share=(0.02, 0.06), min_area_share=0.01, min_rectangularity=0.85, min_substrate_px=50, min_substrate_lift=1.0, max_substrate_chroma=15.0, min_side_share=0.15, min_edge_step=3.0)

The uniform patch at `seed`, and the ring of substrate just outside it.

`image` is a path, a BGR (or BGRA) array, or a grey array, 8-bit. `seed` is
`"centre"` or an `(x, y)` pixel inside the patch; its colour is the median of a
window `seed_share` of the frame’s shorter side across. Pixels within the Otsu
split of the CIELAB distance to it, clamped to `[min_delta_e, max_delta_e]`, are
candidates, and the connected candidate region at the seed is the patch.

`edge_margin_share` erodes the interior, and `ring_share` places the
substrate ring, both as shares of the patch’s shorter side. The verdict fails, with
a note saying why, when the patch is under `min_area_share` of the frame, less
rectangular than `min_rectangularity` (area over its minimum-area rectangle’s:
where a pale patch leaked into the paper), cut by the frame’s edge, or when the
ring holds under `min_substrate_px` pixels of substrate, substrate no lighter than
the patch by `min_substrate_lift` L\*, or substrate on fewer than three sides
(`min_side_share` of that side’s ring each), or when a side of the patch has no
colour step of `min_edge_step` across it – the sign of a region that leaked into
shaded paper. A failed verdict on a leaked region is retried at a tighter
threshold.

* **Return type:**
  [`PatchRegions`](inkmap.locate.patch.html.md#inkmap.locate.patch.PatchRegions)

### inkmap.measurability(ink_map, `*`, min_pixels=50)

Judge whether a foreground/background measurement can be trusted here.

Returning a number quietly biased by 30% is worse than refusing, so this is checked
up front and attached to every [`Measurement`](#inkmap.Measurement).

* **Return type:**
  [`Measurability`](inkmap.photometry.html.md#inkmap.photometry.Measurability)

### inkmap.measure(image, ink_map, `*`, linearize=True, flatten=False, margin=None, robust=True)

Aggregate `image` over the safe foreground and background pixels of `ink_map`.

`image` is a path or an array (a float one with `linearize=False`). It need not
be the one the mark was located in: any frame registered to it works, which is the
usual way to measure a different exposure, channel or modality using geometry
established once on the sharpest frame.

`linearize` undoes sRGB encoding first – leave it on for anything from a normal
camera pipeline, off for already-linear data. `flatten` divides out a fitted
illumination field. `robust` reports medians alongside means; on real photographs
they diverge exactly where something is wrong, which makes the pair a free
diagnostic.

* **Return type:**
  [`Measurement`](inkmap.photometry.html.md#inkmap.photometry.Measurement)

### inkmap.measurement_mask(ink_map, `*`, kind='foreground', purity=0.999, margin=None)

Pixels safe to measure: geometrically pure, then eroded clear of edges.

`kind` selects `"foreground"` or `"background"`. `purity` is the coverage
threshold for “pure”; the default demands essentially total coverage, which is the
point – a partially covered pixel biases the mean toward the other class.

This is the mask to use for a measurement. [`InkMap.foreground_mask()`](#inkmap.InkMap.foreground_mask) is for
display and for anything that only needs a label.

* **Return type:**
  `ndarray`

### inkmap.measurement_weight(coverage, `*`, blur_sigma=None, radius=None, inside=None, kind='foreground', sigmas=2.0)

Blur-aware weight in `[0, 1]`: how safe each pixel is to *measure*.

Coverage says a pixel lies entirely under foreground. That is necessary but not
sufficient: the point spread function leaks neighbouring signal into interior
pixels, and that contamination has a different footprint from partial area
coverage – so no coverage-based weighting removes it. The fix is spatial: require
a pixel’s whole neighbourhood to be foreground, out to the radius the blur reaches.

Implemented as grayscale morphological erosion of the coverage map, which is exactly
“the minimum coverage within radius r” – continuous rather than a hard mask, so a
pixel one step from an edge is down-weighted rather than trusted or discarded.

Give either `radius` (pixels, wins if both are given) or `blur_sigma`, from
which the radius is `sigmas * blur_sigma`.

* **Return type:**
  `ndarray`

### inkmap.observed_coverage(gray, placement, `*`, polarity=Polarity.FOREGROUND_IS_DARK, yule_nielsen_n=1.0, percentile=5.0)

Apparent coverage read from the photograph itself (Murray-Davies).

Endmember values are estimated from the mark’s own pixels – its background region
gives the substrate endpoint, its foreground core the solid endpoint – so no
external calibration target is needed. Percentiles rather than extremes, so a
specular highlight cannot define an endpoint.

`yule_nielsen_n` > 1 compensates for lateral light scattering in the substrate,
which otherwise inflates apparent coverage above geometric coverage. n = 1 is plain
Murray-Davies; the right value is substrate- and wavelength-specific and should be
fitted, not guessed.

The result is *apparent*, not geometric, coverage. Do not silently substitute it
for [`coverage_map()`](#inkmap.coverage_map).

* **Return type:**
  `ndarray`

### inkmap.place(model, quad, `*`, inclusive_pixel_corners=False, locator='manual', \*\*metadata)

Place a model at a known quadrilateral – the universal escape hatch.

`quad` is four `(x, y)` image points in the *model’s* own corner order: the
point corresponding to model-space `(0, 0)` first, then clockwise. Order matters
and is not inferred: sorting corners by image position silently mislabels them once
the mark is rotated past 45 degrees.

Use this for anything without a decoder – printed letters, logos, engraved marks –
or when you already know where the mark is and only want the coverage machinery.

* **Return type:**
  [`Placement`](inkmap.types.html.md#inkmap.types.Placement)

### inkmap.refine_placement(gray, placement)

`placement` with its transform refined to sub-pixel accuracy (ECC on `gray`), as
`analyze()` does before measuring; the original transform is kept when the refinement
fails or scores below [`config.ECC_MIN_CORRELATION`](inkmap.config.html.md#inkmap.config.ECC_MIN_CORRELATION) (`refined` says which, `score`
is the correlation).

Public for callers that locate codes, skip the coverage analysis (a code that is only
decoded and posed, never measured) and still want the pose `analyze()` would give.

* **Return type:**
  [`Placement`](inkmap.types.html.md#inkmap.types.Placement)

### inkmap.srgb_to_linear(image)

Undo the sRGB transfer function, returning float in `[0, 1]`.

Averaging pixel values without this is a real error, not a nicety: sRGB values are
perceptually encoded, so the mean of encoded values is not the encoded mean
intensity. Any difference between two exposures compounds it. Apply before any
arithmetic that claims to be about light.

The piecewise IEC 61966-2-1 curve, not the 2.2 power approximation.

* **Return type:**
  `ndarray`

### Modules

| [`locate`](inkmap.locate.html.md#module-inkmap.locate)         | Locators: finding where a model sits in an image.                                            |
|--------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------|
| [`models`](inkmap.models.html.md#module-inkmap.models)         | Shape models: what the foreground is expected to look like.                                  |
| [`geometry`](inkmap.geometry.html.md#module-inkmap.geometry)     | Model space <-> image space: transforms, and refining them against the photograph.           |
| [`photometry`](inkmap.photometry.html.md#module-inkmap.photometry) | Turning masks into measurements that are actually valid.                                     |
| [`config`](inkmap.config.html.md#module-inkmap.config)         | Tunable defaults, in one place.                                                              |
| [`corpus`](inkmap.corpus.html.md#module-inkmap.corpus)         | The real-photograph test corpus: 384 photographed marks in the wild, from Wikimedia Commons. |
| [`coverage`](inkmap.coverage.html.md#module-inkmap.coverage)     | Per-pixel foreground coverage: the 0..1 value, and which one you want.                       |
| [`synth`](inkmap.synth.html.md#module-inkmap.synth)           | Synthetic scenes with exact ground truth.                                                    |
| [`types`](inkmap.types.html.md#module-inkmap.types)           | The data types the whole package speaks in.                                                  |
| [`viz`](inkmap.viz.html.md#module-inkmap.viz)               | Visual overlays, for checking that a result is actually right.                               |
