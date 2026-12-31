# Third-party notices

## Lucide Icons

The settings icon in `stamper/ui/icons.py` comes from the official
[Lucide repository](https://github.com/lucide-icons/lucide/blob/main/icons/settings.svg).

ISC License

Copyright (c) 2026 Lucide Icons and Contributors

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted, provided that the above
copyright notice and this permission notice appear in all copies.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH
REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY
AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT,
INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM
LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR
OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
PERFORMANCE OF THIS SOFTWARE.

## Interface translations

The 47 additional language packs in `stamper/ui/locales` were translated
offline from the application's own interface text, with manual edits to
the main controls and the signature import instructions. Tools used during
development included [Argos Translate models](https://github.com/argosopentech/argospm-index),
[OPUS-MT](https://github.com/Helsinki-NLP/Opus-MT) by Jörg Tiedemann and
Santhosh Thottingal ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)
for the original OPUS models credited in the packages) and
[Meta M2M-100](https://huggingface.co/facebook/m2m100_418M) with
[CTranslate2](https://github.com/OpenNMT/CTranslate2).
The application distributes the edited text only. It includes no translation
models and requires no online translation service.
