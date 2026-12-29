# Quant Suite

By Chroma Financial: one home for the Researching, Backtesting and Trading terminals. This is where Quant Suite's installers
and updates are published. Get the newest from [Releases](https://github.com/TylarKapoor/quant-suite-releases/releases/latest).

## Windows

`Quant-Suite-Setup-<version>.exe`. Run it, click Install, and it opens. There is no administrator prompt. If Windows says it
"protected your PC", click **More info**, then **Run anyway**.

## Mac

`Quant-Suite-<version>-mac.dmg`, for a Mac with Apple silicon (M1 or later) and macOS 14 or later. Open it, drag
**Quant Suite** to **Applications**, and open it from there.

The app isn't signed with an Apple developer certificate, so macOS stops it the first time it is opened after a download. To
let it run, try to open it once, then open **System Settings**, go to **Privacy & Security**, and click **Open Anyway** beside its
name (it stays there for about an hour, and asks for your password). Updates made from inside the app don't ask again.

The terminals come inside, on both. Installed copies check here for new versions by themselves, and install them from
Settings in one click. (The `.zip` files are what a Mac updates itself from; there is no need to download them.)

## How the Mac version is made

Every release is built and published on Windows. When one appears here, [Mac version](.github/workflows/mac.yml) takes the app
out of its installer, puts it together for a Mac, tries it, has the Mac version before it update itself to it, and adds it to
the same release a few minutes later. When GitHub has no Mac free, which happens, it is
[tried again](.github/workflows/mac-again.yml) for ten hours or more. Until then an installed Mac says that the version isn't
ready for macOS yet, and goes on looking for it.

`python3 mac/build.py Quant-Suite-Setup-<version>.exe` does the same on any Apple silicon Mac that has
[uv](https://docs.astral.sh/uv/).
