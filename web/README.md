# ClaveÚnica browser assets

Serve this directory locally at `/assets/cu/`. Link `claveunica.css` and copy the anchor in `index.html`; `/auth/login` belongs to your backend. No bundler or JavaScript is needed. Use a protected POST form for logout; never fetch the provider logout endpoint. See [the host examples](../examples/README.md) and the [ADR](../docs/ADR.md).

`getSession()` is an optional same-origin ESM helper. Display names using `textContent`, not `innerHTML`. It returns the host's identity/session, never provider tokens.

The [official button guide](https://wikiguias.digital.gob.cl/Manuales/Bot%C3%B3nCU) defines the colors, 24 px icon, Roboto bold, 48 px minimum height, focus ring, `rounded-middle`, `rounded-full`, `btn-color-highContrast` and `btn-fw` variants. The guide's `48x` typo is corrected to `48px`. Use only for ClaveÚnica authentication, not unrelated calls to action.

## Asset notices

- `cu-blanco.svg`: `@gobdigital-cl/gob.cl` 3.0.10, `src/svg/claveunica.svg`, with a white fill. SHA-256: `862143183f2f3356ef8eb0c6a1abe99acf11a1aacc3462dcb2af709eccd5317f`. The package declares MIT; its notice is in `assets/gob-cl-LICENSE.txt`. The ClaveÚnica [trademark terms](../README.md#license-and-trademarks) apply.
- Roboto Latin variable WOFF2: `@fontsource-variable/roboto` 5.3.0, unchanged, under SIL Open Font License 1.1 (`assets/roboto-LICENSE.txt`). No remote font requests.
