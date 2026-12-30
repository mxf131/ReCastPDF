// PDF2R GB/T 1.1 & V2 Line-by-Line Facsimile Vector Template Library
#import "@preview/mitex:0.2.7": *

#let gbt-body-font = ("SimSun", "Times New Roman", "Liberation Serif")
#let gbt-hei-font = ("SimHei", "Arial", "Liberation Sans")
#let gbt-code-font = ("Consolas", "SimSun", "Courier New")

// Clean running header/footer matching official GB/T & YY/T standards (NO full-width header bar!)
#let make-gbt-header(std-code, page-num, is-odd) = {
  if std-code == "" and page-num == "" {
    none
  } else {
    set text(font: gbt-hei-font, size: 9pt, fill: luma(20))
    if is-odd {
      align(right, strong(std-code))
    } else {
      align(left, strong(std-code))
    }
  }
}

#let make-gbt-footer(page-num, is-odd) = {
  if page-num == "" {
    none
  } else {
    set text(font: gbt-body-font, size: 9pt, fill: luma(25))
    if is-odd {
      align(right, page-num)
    } else {
      align(left, page-num)
    }
  }
}

// Placed normalized header/footer for full-bleed (margin: 0mm) Facsimile pages
#let place-facsimile-header-footer(page-w, page-h, std-code, page-num, is-odd) = {
  let margin-x = 20mm
  let inner-w = page-w - margin-x * 2
  if std-code != "" {
    place(top + left, dx: margin-x, dy: 16mm)[
      #box(width: inner-w)[
        #make-gbt-header(std-code, page-num, is-odd)
      ]
    ]
  }
  if page-num != "" {
    place(top + left, dx: margin-x, dy: page-h - 17mm)[
      #box(width: inner-w)[
        #make-gbt-footer(page-num, is-odd)
      ]
    ]
  }
}

// V2 Elastic Line Box: locks text to exact original (dx, dy, target-w)
// - Micro-compresses horizontally if edited text slightly exceeds target-w
// - Smoothly distributes tracking on justified lines to match original right edge x1
#let facsimile-line(dx, dy, target-w, align-mode: "left", n-gaps: 1, tracking-base: 0em, body) = {
  place(top + left, dx: dx, dy: dy)[
    #set par(first-line-indent: 0pt, leading: 0.4em)
    #context {
      let measured = measure(body)
      if measured.width > target-w and target-w > 3mm {
        let ratio = calc.max(0.60, target-w / measured.width)
        box(width: target-w)[
          #scale(x: ratio * 100%, y: 100%, origin: top + left, reflow: true)[#body]
        ]
      } else if align-mode == "justify" and n-gaps >= 3 and measured.width > target-w * 0.68 and target-w > 10mm {
        let extra = calc.min(2.2pt, (target-w - measured.width) / n-gaps)
        box(width: target-w + 1mm)[
          #text(tracking: extra)[#body]
        ]
      } else if align-mode == "center" {
        box(width: target-w)[#align(center, body)]
      } else if align-mode == "right" {
        box(width: target-w)[#align(right, body)]
      } else {
        box(width: target-w + 3mm)[#body]
      }
    }
  ]
}

// V2 Vector Diagonal Slash Header Cell (e.g. "项目 / 指标")
#let facsimile-diagonal-cell(top-right, bottom-left, font-size: 8.5pt, font-family: gbt-body-font) = {
  box(width: 100%, height: 100%, inset: 0pt)[
    #place(top + left)[#line(start: (0%, 0%), end: (100%, 100%), stroke: 0.45pt + luma(50))]
    #place(top + right, dx: -2pt, dy: 2pt)[
      #text(font: font-family, size: font-size)[#top-right]
    ]
    #place(bottom + left, dx: 2pt, dy: -2pt)[
      #text(font: font-family, size: font-size)[#bottom-left]
    ]
  ]
}

// V2 Decorative Vector Graphics (horizontal rules, callout border rects, shading blocks)
#let facsimile-graphic-hline(dx, dy, len, stroke-pt: 0.6pt, stroke-color: black) = {
  place(top + left, dx: dx, dy: dy)[
    #line(length: len, stroke: stroke-pt + stroke-color)
  ]
}

#let facsimile-graphic-rect(dx, dy, w, h, stroke-pt: 0.6pt, stroke-color: luma(50), fill-color: none) = {
  place(top + left, dx: dx, dy: dy)[
    #rect(width: w, height: h, stroke: stroke-pt + stroke-color, fill: fill-color)
  ]
}

// Domestic Chinese Standard Cover Page matching official Standards Press of China layout
#let render-standard-cover(
  ics: "",
  ccs: "",
  emblem: "",
  banner: "中华人民共和国国家标准",
  std-code: "",
  replaces: "",
  title-cn: "",
  title-en: "",
  issue-date: "",
  implement-date: "",
  issuing-body: "",
) = {
  set par(first-line-indent: 0pt, leading: 0.72em)

  // Top row: left ICS/CCS, right bold standard emblem (GB / YY / JB / HG...)
  grid(
    columns: (1fr, auto),
    align: (left + top, right + top),
    [
      #set text(font: gbt-hei-font, size: 10.5pt)
      #if ics != "" [#ics \ ]
      #if ccs != "" [#ccs]
    ],
    if emblem != "" [
      #text(font: ("Arial Black", "Arial", "SimHei"), size: 38pt, weight: "black", tracking: 1pt)[#emblem]
    ] else [],
  )

  v(10pt)
  align(center)[
    #text(font: gbt-body-font, size: 22pt, weight: "bold", tracking: 1.5pt)[#banner]
  ]

  // Official order: Standard number RIGHT-ALIGNED ABOVE the horizontal rule!
  v(12pt)
  align(right)[
    #text(font: gbt-hei-font, size: 12pt, weight: "bold")[#std-code]
    #if replaces != "" [
      \ #v(2pt)
      #text(font: gbt-body-font, size: 9.5pt)[#replaces]
    ]
  ]
  v(8pt)
  line(length: 100%, stroke: 0.9pt + black)

  // Main CN & EN Titles centered in middle zone
  v(1fr)
  align(center)[
    #block(width: 90%)[
      #text(font: gbt-hei-font, size: 21pt, weight: "bold")[#title-cn]
      #if title-en != "" [
        #v(14pt)
        #text(font: ("Times New Roman", "SimSun"), size: 11.5pt, weight: "bold")[#title-en]
      ]
    ]
  ]
  v(1.25fr)

  // Issue & Implementation Dates ABOVE the bottom rule
  grid(
    columns: (1fr, 1fr),
    align: (left, right),
    text(font: gbt-hei-font, size: 11pt)[#if issue-date != "" [#issue-date 发布]],
    text(font: gbt-hei-font, size: 11pt)[#if implement-date != "" [#implement-date 实施]],
  )
  v(6pt)
  line(length: 100%, stroke: 0.9pt + black)
  v(12pt)

  // Issuing Body
  align(center)[
    #text(font: gbt-hei-font, size: 14pt, weight: "bold")[#issuing-body]
    #if issuing-body != "" [
      #h(1.2em) #text(font: gbt-body-font, size: 12pt)[发 布]
    ]
  ]
  v(12pt)
}

// Heading renderer for GB/T flow mode (registers native PDF Outline Bookmarks)
#let gb-heading(level: 1, centered: false, outlined: true, font-size: 10.5pt, gap: 0.55em, body) = {
  let sz = if level == 1 {
    if centered { font-size + 3pt } else { font-size + 1.5pt }
  } else if level == 2 {
    font-size + 0.5pt
  } else {
    font-size
  }
  show heading: it => {
    let styled = text(font: gbt-hei-font, size: sz, weight: "bold", it.body)
    block(above: gap * 1.15, below: gap * 0.7, sticky: true, width: 100%)[
      #if centered { align(center, styled) } else { styled }
    ]
  }
  heading(level: level, outlined: outlined, body)
}

// TOC entry with crisp dot leader
#let gb-toc-entry(title, page-ref, font-size: 10.5pt) = {
  block(above: 0.25em, below: 0.25em, width: 100%)[
    #set text(font: gbt-body-font, size: font-size)
    #title #box(width: 1fr, repeat[.]) #page-ref
  ]
}

// Paragraph with GB/T 1.1 body formatting
#let gb-paragraph(indent: 2em, gap: 0.55em, body) = {
  block(above: 0pt, below: gap, width: 100%)[
    #set par(first-line-indent: (amount: indent, all: true), justify: true)
    #body
  ]
}

// Formula block (MiTeX math/chemical + optional right-aligned formula number)
#let gb-formula(latex-str, number: "", gap: 0.5em, fallback: false) = {
  block(above: gap * 0.8, below: gap * 0.8, width: 100%)[
    #grid(
      columns: (1fr, auto, 1fr),
      align: (left, center + horizon, right + horizon),
      [],
      if fallback {
        box(fill: luma(246), inset: 4pt, radius: 2pt, text(font: gbt-code-font, size: 9.5pt, latex-str))
      } else {
        mitex(latex-str)
      },
      if number != "" { text(font: gbt-body-font, size: 10pt, number) } else { [] },
    )
  ]
}

// Code / protocol block for IT/communication standards
#let gb-code(code-text, font-size: 8.8pt, gap: 0.5em) = {
  block(
    width: 100%,
    above: gap * 0.7,
    below: gap * 0.8,
    inset: 6pt,
    fill: luma(248),
    stroke: 0.45pt + luma(180),
    radius: 2pt,
  )[
    #set text(font: gbt-code-font, size: font-size)
    #set par(leading: 0.55em, first-line-indent: 0pt)
    #raw(code-text)
  ]
}

// Footnote block
#let gb-footnote(body, font-size: 8.8pt) = {
  block(above: 0.4em, below: 0.25em, width: 100%)[
    #line(length: 28%, stroke: 0.4pt + luma(90))
    #v(2pt)
    #set text(font: gbt-body-font, size: font-size)
    #set par(first-line-indent: 0pt, leading: 0.55em)
    #body
  ]
}

// Clean PNG or VTracer SVG figure embed with centered Heiti caption
#let gb-figure(img-path, width-pct: 80%, max-height: 90mm, caption: "", font-size: 9.5pt, gap: 0.55em) = {
  block(above: gap * 0.8, below: gap * 0.9, width: 100%)[
    #align(center)[
      #image(img-path, width: width-pct, height: auto, fit: "contain")
    ]
    #if caption != "" [
      #v(3pt)
      #align(center)[
        #text(font: gbt-hei-font, size: font-size, weight: "bold")[#caption]
      ]
    ]
  ]
}
