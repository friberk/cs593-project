# Third-party notices (`apps/web`)

Source that was ported or closely followed, beyond the shadcn/ui components the CLI vendors. The licence
texts below are copied verbatim from each upstream repository's licence file.

## Bricklane (reui-pro-block)

Source: <https://github.com/caovc/reui-pro-block>

Copyright (c) 2026 caovc

| Our file                                  | Taken from                                 | What changed                                                                                                                                                                                                                                                                                                                                                                                                                        |
| ----------------------------------------- | ------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `src/shared/ui/canvas/canvas-toolbar.tsx` | `flow-canvas-toolbar.tsx`                  | Radix to Base UI (`asChild` to `render`, `onSelect` to `onClick`); Tailwind utilities and our tokens instead of its stylesheet; undo/redo dropped, select/hand and the lock rebuilt as shadcn toggles; a Base UI `Toolbar` (roving focus, one tab stop); a name and a tooltip with its shortcut on every control; a `Panel` instead of an absolutely positioned card; the zoom menu added (the view menu moved to the header's "…") |
| `src/shared/ui/canvas/floating-panel.tsx` | the details aside in `flow-gantt-flow.tsx` | Measurements only (top right, 384 px wide, a 44 px head, one scroll body); no code is copied. Rebuilt as a React Flow `Panel` from shadcn parts; no footer and no tabs                                                                                                                                                                                                                                                              |

Bricklane's stylesheet (`flow-gantt-refined.css`) is never ported.

```
MIT License

Copyright (c) 2026 caovc

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## ReUI (Keenthemes)

Source: <https://github.com/keenthemes/reui>

Copyright (c) 2025 Keenthemes Inc

The `@reui` registry is configured in `components.json`, but no ReUI item is installed yet. Items install
into `src/components/reui/`, and their files carry no licence header, so each one added is listed here by
hand, with the file it became.

```
MIT License

Copyright (c) 2025 Keenthemes Inc

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
```
