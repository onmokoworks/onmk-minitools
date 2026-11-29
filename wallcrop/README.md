# WallCrop

マルチモニター用の壁紙を、1枚の画像の位置と大きさを決めるだけで作る Windows 用ツールです。

- **全体で1枚**: 1枚の画像をすべてのモニターにまたがせる
- **モニターごと**: 同じ画像を、モニターそれぞれに別の位置・大きさで置く
- 画像が届かない所は黒・白・好きな色で埋める（小さい画像を無地の上に載せられる）
- **高画質化**: イラスト向けの超解像モデルで拡大してから壁紙にする
- Ctrl+Z / Ctrl+Y で元に戻す・やり直す

モニターの並びと解像度は Windows から実寸で読み取ります（縦置き・解像度違いの混在も可）。

## 必要なもの

- Windows 10 / 11
- Python 3（3.13 で動作確認）
- 高画質化を使う場合: NVIDIA の GPU を推奨（CPU でも動きますが非常に遅い）

## 入れ方

`setup.bat` を実行します。仮想環境を作り、ライブラリ、PyTorch（CUDA 12.6 版・約 2.5GB）、モデル（約 520MB）を取得します。

高画質化が要らない場合は、PyTorch とモデルは不要です。

```
py -3 -m venv .venv
.venv\Scripts\python -m pip install wxPython Pillow
```

## 使い方

`start.bat` で起動します。画像はボタンから開くか、ウィンドウへドロップします。

| 操作 | 動き |
|---|---|
| ドラッグ | 移動（Shift で水平・垂直のみ） |
| ホイール | ポインターの位置を中心に拡大・縮小（Shift で細かく） |
| 矢印キー | 1px 移動（Shift で 10px） |
| Ctrl+Z / Ctrl+Y | 元に戻す / やり直す |
| Ctrl+O | 画像を開く |

「壁紙に適用」で、いま見えている配置をそのまま壁紙にします。作った壁紙画像と最後の配置は `%APPDATA%\wallcrop` に保存されます。

### 高画質化

「高画質化...」でモデルを選ぶと、開いている画像全体を拡大し、元画像と同じフォルダーに `元の名前_モデル名_倍率x.png` として保存して、同じ配置のまま差し替えます。元の画像は変更しません。倍率は、いまの配置で必要な大きさまで（モデルの倍率が上限）に抑えます。

| モデル | 性格 |
|---|---|
| IllustrationJaNai V3 detail（DAT2・4倍） | 質感と細部を残す。既定 |
| IllustrationJaNai V3 denoise（DAT2・4倍） | 網点や印刷ノイズを消す |
| IllustrationJaNai V3 detail（HAT L・4倍） | 最高品質、重い |
| AnimeSharpV4（RCAN・2倍） | 輪郭くっきり、速い |

モデルを個別に取得するには `python get_models.py illust_detail` のようにキーを指定します。

## ライセンス

WallCrop のコードは [MIT License](../LICENSE) です。

モデルはこのリポジトリには含まれず、`get_models.py` が配布元から取得します。モデルは MIT ではなく、いずれも CC BY-NC-SA 4.0（非商用）です。

- [IllustrationJaNai V3](https://github.com/the-database/MangaJaNai) — the-database
- [AnimeSharpV4](https://huggingface.co/Kim2091/2x-AnimeSharpV4) — Kim2091

読み込みには [spandrel](https://github.com/chaiNNer-org/spandrel) を使っています。
