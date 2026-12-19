# HanhuaTmpFontFix（中文字体修复插件）

给使用 TextMeshPro 的 Unity（IL2CPP）游戏补中文字体。用于 XUnity 自带的
`FallbackFontTextMeshPro` 直接抛 `NullReferenceException` 的游戏 —— 根因是这些游戏把
`AssetBundle.*`、`Font.CreateDynamicFontFromOSFont` 之类接口裁掉了，任何依赖它们加载字体包的做法都会失败。

做法：
1. `new Font()` + `Font.Internal_CreateFontFromPath(font, ttf)` 直接从 TTF 建 Font；
2. `TMP_FontAsset.CreateFontAsset(..., AtlasPopulationMode.Dynamic)` 生成动态图集（按需出字，不预烘焙）；
3. 挂到 `TMP_Settings.fallbackFontAssets` 和每个 `TMP_FontAsset.fallbackFontAssetTable`；
4. 每 5 秒巡检一次，覆盖之后新加载的字体资源。

字体来源优先级：游戏根目录 `hanhua_font.ttf` → 根目录任意 `*.ttf/*.otf` → 系统黑体/等线/楷体/仿宋。

## 编译

```cmd
dotnet build -c Release
```

csproj 里的 `GameDir` 指向一个**已经跑过 BepInEx 并生成好 `BepInEx/interop`**的 IL2CPP 游戏目录，
用来引用 interop 程序集（这些程序集版本号是 0.0.0.0，所以编译产物在别的 IL2CPP 游戏里通常也能加载）。
产物 `HanhuaTmpFontFix.dll` 放到 `BepInEx/plugins/` 即生效，日志前缀 `[HanhuaTmpFontFix]`。
