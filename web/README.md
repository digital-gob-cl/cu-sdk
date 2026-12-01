# claveunica-web

[![npm](https://img.shields.io/npm/v/claveunica-web.svg)](https://www.npmjs.com/package/claveunica-web)

Add the official ClaveÚnica login button to your site with plain HTML and CSS. The package also includes an optional browser helper. It works with any backend that uses [`cu-sdk`](https://crates.io/crates/cu-sdk), [`claveunica-sdk`](https://pypi.org/project/claveunica-sdk/) or [`claveunica-server`](https://www.npmjs.com/package/claveunica-server).

## Installation

```sh
npm install claveunica-web
```

You can also copy the files into your static assets. You need no bundler or JavaScript.

## Usage

1. Serve the files at `/assets/cu/`.
2. Link `claveunica.css`.
3. Copy the button from `index.html`. It points to `/auth/login` on your backend.

To log out, use a POST form protected against CSRF. Your backend then redirects the browser to the ClaveÚnica logout address. A `fetch` call does not end the ClaveÚnica session.

`getSession()` is an optional helper that reads your backend's session on the same origin. It returns your application's identity and session, never provider tokens. Show names with `textContent`, not `innerHTML`.

The button follows the [official button guide](https://wikiguias.digital.gob.cl/Manuales/Bot%C3%B3nCU). That includes its colors, 24 px icon, Roboto bold, 48 px minimum height and focus ring. It includes the `rounded-middle`, `rounded-full`, `btn-color-highContrast` and `btn-fw` variants. Use it only to log in with ClaveÚnica.

See the [complete backend examples](https://github.com/digital-gob-cl/cu-sdk/blob/main/examples/README.md).

## Asset notices

- `cu-blanco.svg`: `@gobdigital-cl/gob.cl` 3.0.10, `src/svg/claveunica.svg`, with a white fill. SHA-256: `862143183f2f3356ef8eb0c6a1abe99acf11a1aacc3462dcb2af709eccd5317f`. The package declares MIT; its notice is in `assets/gob-cl-LICENSE.txt`. The ClaveÚnica [trademark terms](https://github.com/digital-gob-cl/cu-sdk#licencia-y-marca) apply.
- Roboto Latin variable WOFF2: `@fontsource-variable/roboto` 5.3.0, unchanged, under SIL Open Font License 1.1 (`assets/roboto-LICENSE.txt`). No remote font requests.
