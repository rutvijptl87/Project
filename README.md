# Creator DWG (Android)

DWG to DXF + PDF converter for Creator Consultant, packaged as an Android app.
The drawing is converted on the phone: nothing is uploaded.

- Opens DWG (and DXF) files from the phone's storage, WhatsApp downloads, Drive etc.
- Saves DXF and PDF files to **Downloads/Creator DWG**.
- Several sheets in one drawing: separate PDFs, one PDF with one sheet per page, or everything on one page.
- Works offline (fonts fall back to the system font without internet).

## How the APK is built

GitHub Actions builds the APK on every push to the `android-dwg-app` branch
(`.github/workflows/build-apk.yml`) and publishes it under **Releases** as
`CreatorDWG-1.0.N.apk`. You can also run it by hand: Actions -> Build Creator DWG APK -> Run workflow.

## Install on a phone

1. Open the repository's Releases page on the phone and download the newest `CreatorDWG-1.0.N.apk`.
2. Open the file. Android asks to allow installs from your browser or file manager: allow it once.
3. Updates: install the newer APK over the old one. Settings and the app stay; it is signed with the same key.

## Notes

- Requires Android 10 or later.
- The signing key is `app/keystore/creator-dwg.jks` (password in `app/build.gradle`). This repository is public, so
  anyone could sign an app with this key. It is fine for an office tool installed by hand; do not use this key for a Play Store app.
- Converter engine: LibreDWG (GPL-3.0) via libredwg-web 0.9.3. PDF: jsPDF 2.5.1. ZIP: JSZip 3.10.1.
- Model space is plotted; layouts, SHX fonts (shown as Helvetica), 3D solids and xrefs are not.

## Windows version

`desktop/` builds `Creator DWG.exe` (Go). Copy `app/src/main/assets/www` to `desktop/www` (use the PC page variant), then:
`GOOS=windows GOARCH=amd64 CGO_ENABLED=0 go build -trimpath -ldflags "-s -w -H windowsgui" -o "Creator DWG.exe" .`
