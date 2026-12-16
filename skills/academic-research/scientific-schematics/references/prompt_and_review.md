# Prompt Templates, Visual Review Rubric, and Worked Examples

Reusable prompt boilerplate, visual critique rubric, iteration templates, and worked scientific diagram prompts.

---

## 1. Reusable Scientific Diagram Prompt Boilerplate

Append or integrate these guidelines into any schematic generation prompt:

```text
STYLE & VISUAL QUALITY:
- Flat 2D publication-ready scientific diagram on a pure white background (#FFFFFF)
- Clean, crisp vector-style lines and geometric shapes (no 3D bevels, drop shadows, gradients, or background textures)
- High contrast for screen readability and print reproduction
- Generous whitespace and balanced margins to prevent crowding

TYPOGRAPHY & LABELS:
- Clean, modern sans-serif font (Arial / Helvetica style), consistent sizing across hierarchy
- Large, easily legible labels (readable even when scaled down to single-column print width)
- All text horizontal (avoid vertical/rotated labels unless strictly needed on a y-axis)
- Render all quoted labels verbatim with exact spelling; zero overlapping or clipped text

COLOR & ACCESSIBILITY:
- Use a restrained, colorblind-friendly palette (Okabe-Ito inspired: light pastel fills with darker matching borders and black text)
- Encode categories redundantly with shapes, borders, or line styles (not color alone)
- Maintain clear contrast when converted to grayscale

LAYOUT & INTEGRITY:
- Clear logical reading flow (explicitly left-to-right or top-to-bottom)
- Align nodes cleanly on an invisible grid with uniform spacing
- Draw ONLY the specified components and connections; do not invent extra blocks or numbers

STRICT NEGATIVE CONSTRAINTS:
- Do NOT include "Figure 1:", "Fig. 1", titles, or captions at the top or bottom
- Do NOT include decorative clip art, watermarks, or photorealistic embellishments
```

---

## 2. Cross-Model Prompting Tips

1. **Quote every exact label:** Wrap critical short strings in `"double quotes"` (e.g., `"Multi-Head Attention"`, `"n = 350"`). Keep each label short (2–5 words); move long explanations into the paper caption.
2. **State the aspect ratio explicitly:** Wide architectures look cramped in a `1:1` square. Match the canvas to the layout (`16:9` or `2:1` for multi-stage horizontal pipelines; `3:4` for vertical CONSORT/PRISMA trees; `4:3` for compact blocks).
3. **Prefer Image Edit over Full Regeneration for Round 2+:** Once composition is right, pass `_v1.png` as reference and request surgical edits rather than regenerating from scratch.
4. **Limit density per figure:** Image models degrade sharply beyond ~12–15 labeled boxes. For complex methods, split into two linked panels (`(a) Overview` and `(b) Module Detail`) or generate sub-blocks separately.
5. **Define color by role, not vague aesthetics:** Write `"soft sky-blue fill (#D6EAF8) with dark blue border (#0072B2) for Encoder blocks"` instead of `"nice modern colors"`.

---

## 3. Five-Dimension Visual Review Rubric

When inspecting a generated draft (as a multimodal agent or human reviewer), score each criterion from `0.0` to `2.0` (total `0–10`) and compare against the target document threshold (`journal: 8.5`, `conference/thesis/grant: 8.0`, `preprint/report: 7.5`, `poster: 7.0`, `presentation: 6.5`).

### Scoring Criteria

1. **Scientific Accuracy (0–2 points)**
   - Concepts, components, counts, and notation match the source spec.
   - Relationships and arrow directions are scientifically valid.
   - No hallucinated modules, inverted flows, or contradictory numbers.
2. **Clarity & Readability (0–2 points)**
   - Main takeaway is understandable at a glance.
   - Clear visual hierarchy (primary flow vs. secondary annotations).
   - Remains legible when zoomed out to actual print column width.
3. **Label Quality & Spelling (0–2 points)**
   - Every required element is labeled.
   - **Zero spelling errors**, garbled characters, or truncated words.
   - Consistent casing, font size, and terminology.
4. **Layout & Composition (0–2 points)**
   - Logical reading flow (left-to-right or top-to-bottom).
   - Nodes aligned cleanly with balanced whitespace.
   - No overlapping text, colliding boxes, or misaligned/floating arrows.
5. **Professional Appearance (0–2 points)**
   - Crisp publication-grade styling (clean lines, pure white background).
   - Colorblind-friendly palette with strong foreground/background contrast.
   - No baked-in `"Figure 1:"`, stray artifacts, or unnecessary decoration.

### Structured Review Output Format

Use this compact format to record each review pass (and keep it alongside the figure or in notes for reproducibility):

```text
ITERATION: [1 / 2 / 3]
DOCUMENT TYPE: [journal / conference / preprint / poster / presentation] (Threshold: [X.X]/10)

SCORE: [0.0-10.0]
- Scientific Accuracy: [0-2]
- Clarity & Readability: [0-2]
- Label Quality & Spelling: [0-2]
- Layout & Composition: [0-2]
- Professional Appearance: [0-2]

STRENGTHS:
- [What works well and MUST be preserved in any edit]

ISSUES:
- [Specific, concrete defect #1 — exact box/label/arrow location]
- [Specific, concrete defect #2]

VERDICT: [ACCEPTABLE | EDIT_EXISTING | REGENERATE_FROM_SCRATCH]
```

---

## 4. Iteration Templates

### Template A: Image-to-Image Edit Prompt (Use When Layout Is Good)

Provide the current draft (`_v1.png`) as the reference image and prompt:

```text
Edit this scientific diagram while keeping the exact overall layout, block positions, color scheme, and clean flat 2D white-background style unchanged.

Make ONLY the following targeted fixes:
1. [e.g., Fix the misspelled label "Atention" inside the blue box on the left to read "Multi-Head Attention".]
2. [e.g., Reconnect the dashed arrow so it starts from the right edge of "Encoder Output" and points cleanly into "Cross-Attention".]
3. [e.g., Remove the "Figure 1:" text at the bottom edge completely.]

Do not alter any other correctly spelled labels, boxes, or proportions.
```

### Template B: Full Regeneration Prompt (Use When Layout Is Broken)

```text
[Paste Reusable Scientific Diagram Prompt Boilerplate]

ORIGINAL DIAGRAM SPEC:
[Revised, simplified specification of components, exact labels, and connections]

CRITICAL LAYOUT CORRECTIONS FROM PREVIOUS ATTEMPT:
- Previous attempt failed due to: [e.g., severe box crowding and crossed arrows in the middle stage].
- Fix by: [e.g., using a strict 3-column left-to-right layout with generous horizontal gaps, at most 3 stacked boxes per column, and orthogonal arrows that never cross text].
```

---

## 5. Prompt Engineering Micro-Patterns

**Be Explicit About Layout:**
- Good: `"Strict left-to-right 3-stage pipeline with light dashed group boxes around Stage 1, Stage 2, and Stage 3."`
- Good: `"Vertical top-to-bottom flowchart, one primary stage per row, side callout boxes on the right for exclusions."`
- Avoid: `"Make a nice flowchart."`

**Include Exact Counts & Quantitative Labels:**
- Good: `"Neural network showing Input (784) -> Hidden Layer (128, ReLU) -> Output (10, Softmax)."`
- Good: `"Flowchart with 'Assessed (n = 500)', 'Excluded (n = 150)', and 'Randomized (n = 350)'."`
- Avoid: `"Show sample sizes at each step."`

**Define Arrow Types Explicitly:**
- Good: `"Solid black arrows for forward data flow; dashed orange arrows for gradient updates; blunt-ended red bar (T-bar) for inhibition."`
- Avoid: `"Connect everything with arrows."`

**Specify Contrast & Color Roles:**
- Good: `"Color-code by role using pale Okabe-Ito fills with dark borders and black text: sky blue for frozen modules, soft orange for trainable adapters, mint green for loss objectives."`
- Avoid: `"Use colorful boxes."`

---

## 6. Worked Prompt Examples

### Example 1: ML / AI Method Overview Pipeline (Two-Column, `16:9`)

```text
Flat 2D publication-ready machine learning method overview diagram on a pure white background (#FFFFFF), wide 16:9 horizontal layout, crisp vector-style lines, clean sans-serif typography, no 3D effects or shadows, no "Figure 1:" title or caption.

LAYOUT:
Left-to-right 3-stage pipeline enclosed in three aligned rounded dashed-border panels with generous spacing:
- Left panel labeled "Stage 1: Data Partition": Two stacked boxes — "Forget Set (D_f)" (soft vermillion fill, dark orange border) and "Retain Set (D_r)" (soft sky-blue fill, dark blue border).
- Center panel labeled "Stage 2: Dual-Objective Update": A central box "Base Model (theta)" (light gray fill) feeding into two parallel branches:
  - Upper branch: "Unlearning Loss (L_f)" (soft vermillion fill)
  - Lower branch: "Utility Preservation (L_r)" (soft sky-blue fill)
  Both branches merge into a circle labeled "Gradient Projection" (soft yellow fill) pointing back to "Updated Model (theta')" (mint green fill, dark green border) via a dashed update arrow labeled "Parameter Update".
- Right panel labeled "Stage 3: Evaluation": "Updated Model (theta')" connects to two stacked metric boxes: "Forget Quality" and "Retain Utility" (white fill, dark slate border).

CONNECTIONS:
Solid black orthogonal arrows for forward data flow; dashed orange arrow for parameter update. Every arrow starts and ends cleanly on box borders without crossing text. High contrast black text inside all shapes.
```

### Example 2: Transformer Encoder-Decoder Architecture (`16:9` or `4:3`)

```text
Flat 2D publication-ready neural network architecture diagram of a Transformer encoder-decoder on a pure white background (#FFFFFF), clean sans-serif font, crisp lines, no gradients or shadows, strictly no "Figure 1:" label or caption.

LAYOUT:
Two symmetric vertical columns side-by-side with bottom-to-top data flow and generous whitespace between them:
- Left column ("Encoder Stack", pale sky-blue outer dashed box): Bottom to top — "Input Embedding" -> "+ Positional Encoding" -> "Multi-Head Self-Attention" -> "Add & Norm" -> "Feed-Forward Network" -> "Add & Norm". Include clean curved residual skip-connection arrows around "Multi-Head Self-Attention" and "Feed-Forward Network" into each "Add & Norm".
- Right column ("Decoder Stack", pale orange outer dashed box): Bottom to top — "Output Embedding" -> "+ Positional Encoding" -> "Masked Self-Attention" -> "Add & Norm" -> "Cross-Attention" -> "Add & Norm" -> "Feed-Forward Network" -> "Add & Norm" -> "Linear & Softmax" -> "Output Probabilities". Include residual skip connections into each "Add & Norm".

CONNECTIONS:
Solid black upward arrows within each stack. Draw a prominent dashed dark-blue arrow from the top of the Encoder's final "Add & Norm" across the gap into the right-hand Decoder's "Cross-Attention" box, labeled "Keys & Values". Use dark borders and high-contrast black text throughout.
```

### Example 3: CONSORT Participant Flow Diagram (`3:4` vertical)

> Verify exact CONSORT 2025 accounting for enrollment, allocation, receipt, follow-up, and primary-outcome analysis against your statistical analysis plan.

```text
Flat 2D publication-ready CONSORT clinical trial participant flow diagram on a pure white background (#FFFFFF), vertical 3:4 portrait layout, crisp rectangular boxes, clean sans-serif typography, no shadows, strictly no "Figure 1:" title or caption.

LAYOUT (strict top-to-bottom alignment with centered main spine and side exclusion boxes):
1. Top center box (pale blue fill, dark blue border): "Assessed for eligibility (n = 500)"
   - Right side branch arrow to box (pale orange fill, dark orange border): "Excluded (n = 150) / Age < 18 (n = 80) / Declined (n = 50) / Other (n = 20)"
2. Second center box (pale blue fill): "Randomized (n = 350)"
3. Split symmetrically into two parallel vertical arms:
   - Left arm ("Treatment Arm"):
     - "Allocated & received treatment (n = 175)"
     - "Discontinued intervention (n = 0) / Lost to primary-outcome follow-up (n = 15)"
     - Bottom box (pale green fill, dark green border): "Analyzed for primary outcome (n = 160)"
   - Right arm ("Control Arm"):
     - "Allocated & received control (n = 175)"
     - "Discontinued intervention (n = 0) / Lost to primary-outcome follow-up (n = 10)"
     - Bottom box (pale green fill, dark green border): "Analyzed for primary outcome (n = 165)"

CONNECTIONS:
Clean orthogonal black arrows connecting stages downward. Generous margins and crisp black text inside every box.
```

### Example 4: Biological Signaling Pathway (`3:4` or `4:3`)

> Keep mechanisms scientifically exact (e.g., distinguish nucleotide exchange from phosphorylation in the MAPK cascade).

```text
Flat 2D publication-ready molecular signaling pathway schematic of the simplified EGFR-MAPK cascade on a pure white background (#FFFFFF), vertical top-to-bottom layout, crisp vector-style shapes, clean sans-serif font, no 3D shading, strictly no "Figure 1:" title or caption.

LAYOUT:
- Top horizontal band: Stylized lipid bilayer cell membrane line spanning the width, labeled "Plasma Membrane" on the left. Embedded across the membrane is a receptor dimer labeled "Activated EGFR" (sky-blue rounded rectangle).
- Below membrane (cytoplasmic space), top-to-bottom vertical cascade with generous vertical spacing:
  1. "GRB2 / SOS" (teal rounded box) below EGFR
  2. "RAS-GTP" (orange oval) connected from GRB2/SOS by a solid black arrow labeled "Nucleotide exchange"
  3. "RAF" (purple rounded box) connected from RAS-GTP by a solid black arrow labeled "Activation"
  4. "MEK" (blue rounded box) connected from RAF by a solid black arrow labeled "Phosphorylation"
  5. "ERK" (green rounded box) connected from MEK by a solid black arrow labeled "Phosphorylation"
- Bottom curved dashed boundary labeled "Nuclear Envelope" enclosing a light-gray region labeled "Nucleus", with an arrow from "ERK" entering the nucleus to a label "Gene Transcription".
- Small subtle corner note at bottom-right: "Simplified pathway".

All text black, high contrast, perfectly horizontal, zero overlaps.
```

### Example 5: System / IoT Architecture Block Diagram (`16:9` or `4:3`)

```text
Flat 2D publication-ready IoT system architecture block diagram on a pure white background (#FFFFFF), clean layered bottom-to-top architecture, crisp vector-style boxes, sans-serif font, no gradients or 3D icons, strictly no "Figure 1:" label or caption.

LAYOUT (3 horizontal tiers with generous spacing):
- Bottom tier ("Edge Sensing Layer", light dashed border): Three evenly spaced boxes in pale green fill — "Temperature Sensor", "Humidity Sensor", "Motion Sensor".
- Middle tier ("Embedded Processing"): Centered box "Microcontroller (ESP32)" (pale blue fill), flanked on the left by "Local Display" (pale purple fill) and on the right by "Wi-Fi Module" (pale orange fill).
- Top tier ("Cloud & Client Layer"): "Cloud Server" (light gray fill) on the left connected horizontally to "Mobile App" (pale sky-blue fill) on the right.

CONNECTIONS (clean orthogonal black arrows with clear protocol labels):
- Sensors -> "Microcontroller (ESP32)" labeled "I2C / GPIO"
- "Microcontroller (ESP32)" -> "Local Display" labeled "SPI"
- "Microcontroller (ESP32)" <-> "Wi-Fi Module" labeled "UART"
- "Wi-Fi Module" -> "Cloud Server" labeled "Wi-Fi / MQTT"
- "Cloud Server" <-> "Mobile App" labeled "HTTPS"

Ensure every arrow connects neatly to box edges with no overlapping text.
```
