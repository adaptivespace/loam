# loam's identity

loam's mark is *Horizons*: four soil horizons, the thin top one over fuller ones below. A soil profile's layers are its horizons, as loam's are day to life. The name is always lowercase and has no tagline. The wordmark is Inter Display SemiBold (SIL Open Font License), outlined to paths, so no font ships or loads for it.

| File | Use |
| --- | --- |
| `loam-lockup-light.svg`, `loam-lockup-dark.svg` | Mark and wordmark side by side: the README, release pages |
| `loam-mark-light.svg`, `loam-mark-dark.svg` | The mark in its four colours |
| `loam-mark-mono-light.svg`, `loam-mark-mono-dark.svg` | The mark in one colour, the theme's ink: small and plain places, such as an avatar |
| `loam-social-preview-1280x640-light.png`, `…-dark.png` | The repository's social preview, set in GitHub's settings |
| `loam-master-editable.svg` | Both lockups in named, editable groups: the source to change the mark from |
| `identity-spec.json` | The geometry, colours and contrast ratios |

In the app: `web/public/favicon.svg` (follows the system's light or dark), `web/public/icons/` (the installed app's icons, on the dark tile, and the iOS home screen's), and `web/src/components/Wordmark.svelte`, which draws the mark and wordmark inline, its layers in the `--loam-horizon-1` to `--loam-horizon-4` tokens of `web/src/app.css`.

## Colours

| Horizon | Light, on `#f9f7f3` | Dark, on `#141311` |
| --- | --- | --- |
| 1 (top) | `#716993`, 4.74:1 | `#d7ccec`, 12.15:1 |
| 2 | `#615676`, 6.33:1 | `#c6b6dd`, 9.85:1 |
| 3 | `#48394f`, 9.94:1 | `#b09fca`, 7.66:1 |
| 4 | `#2d2730`, 13.59:1 | `#9a88ae`, 5.75:1 |

The app's accent is the second horizon: `#615676` in light, `#c6b6dd` in dark.
