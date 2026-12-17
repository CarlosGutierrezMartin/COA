# Visual direction

Screen sketches and the data each screen needs: [`showcase.md`](showcase.md).

Base: direction D (atlas, light theme, blue palette inspired by the public
iqvia.com site, no logo, personal-project footer) with a glass language:
translucent surfaces over a light background with very soft blue gradients,
background blur, thin bright borders, wide diffuse shadows, status and policy
chips. The target feeling is a product video: fluid transitions, nothing jumps.

| Element | Rule |
| --- | --- |
| Background | Bluish white with two or three static radial patches of #0C7BC0 at very low opacity |
| Glass surface | White at 60–75 % opacity, 16–24 px background blur, 1 px white border plus a faint inner line in #140B42 |
| Text | #140B42 headings, #2B3A42 body, #606B71 secondary; always on surfaces opaque enough for 4.5:1 contrast |
| Accent and states | #0C7BC0 for action and selection; states (done, running, blocked) always carry text, not colour alone |
| Type | Bricolage Grotesque for headings, Noto Sans for text, IBM Plex Mono for figures, hashes and traces; subset woff2, preloaded |
| Motion | Scroll-guided narrative; 200–400 ms transitions; traces replay at their real timings, sped up |
| Accessibility | `prefers-reduced-transparency` → solid surfaces; `prefers-reduced-motion` → simple crossfades; fully keyboard-usable |

## Performance budget (checked with Lighthouse in CI)

- LCP ≤ 2 s on mobile, CLS < 0.05, ≤ 120 KB compressed JavaScript on first view.
- At most three blurred layers visible at once, never on animated elements.
- Cited PDF pages served as pre-highlighted AVIF/WebP images instead of a PDF viewer.
- Per-question data loaded only when that question is opened.

## Stack

Astro static site, React islands only where there is interaction, D3 imported
by module. Fonts self-hosted with their licence files.
