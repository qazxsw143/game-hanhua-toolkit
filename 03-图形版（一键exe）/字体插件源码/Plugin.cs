using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using BepInEx;
using BepInEx.Logging;
using BepInEx.Unity.IL2CPP;
using Il2CppInterop.Runtime;
using Il2CppInterop.Runtime.Injection;
using TMPro;
using UnityEngine;

namespace HanhuaTmpFontFix
{
    /// <summary>
    /// 给使用 TextMeshPro 的 Unity 游戏补一个中文字体。
    /// 适用于 AssetBundle / 系统字体相关接口被 IL2CPP 剥离的游戏：
    /// 走 Font.Internal_CreateFontFromPath 直接读 TTF，再用 TMP_FontAsset.CreateFontAsset 生成动态字体，
    /// 最后挂到 TMP_Settings 与每个字体资源的 fallback 表上。
    /// </summary>
    [BepInPlugin("hanhua.tmpfontfix", "HanhuaTmpFontFix", "1.0.2")]
    public class Plugin : BasePlugin
    {
        internal static ManualLogSource Logger;

        public override void Load()
        {
            Logger = base.Log;
            try
            {
                ClassInjector.RegisterTypeInIl2Cpp<FontFixBehaviour>();
                AddComponent<FontFixBehaviour>();
                Logger.LogInfo("已排队：等游戏引擎就绪后补中文字体");
            }
            catch (Exception e)
            {
                Logger.LogError("注册修复组件失败：" + e);
                FontFix.Run(Logger, "启动时");
            }
        }
    }

    public class FontFixBehaviour : MonoBehaviour
    {
        public FontFixBehaviour(IntPtr ptr) : base(ptr) { }

        int frames;
        int recheck;

        void Update()
        {
            frames++;
            if (frames == 60)
            {
                FontFix.Run(Plugin.Logger, "首帧");
                recheck = 0;
            }
            else if (frames > 60)
            {
                // 之后每 5 秒补一次，覆盖后续加载的新字体资源
                recheck++;
                if (recheck >= 300)
                {
                    recheck = 0;
                    FontFix.Run(Plugin.Logger, "巡检");
                }
            }
        }
    }

    internal static class FontFix
    {
        static ManualLogSource Log;
        static TMP_FontAsset _cjk;

        public static void Run(ManualLogSource log, string phase)
        {
            Log = log;
            try
            {
                if (_cjk == null) _cjk = BuildCJKFont();
                if (_cjk == null) return;

                int patched = Inject(_cjk);
                if (patched > 0 || phase == "首帧")
                    Log.LogInfo("[" + phase + "] 已给 " + patched + " 个字体资源挂上中文字体");
            }
            catch (Exception e)
            {
                Log.LogError("[" + phase + "] 补字体失败：" + e);
            }
        }

        static string FindTTF()
        {
            string root = Paths.GameRootPath;

            string marker = Path.Combine(root, "hanhua_font.ttf");
            if (File.Exists(marker)) return marker;

            var cand = new List<string>();
            try
            {
                foreach (var f in Directory.GetFiles(root, "*.ttf")) cand.Add(f);
                foreach (var f in Directory.GetFiles(root, "*.otf")) cand.Add(f);
            }
            catch { }
            if (cand.Count > 0) return cand.OrderByDescending(p => new FileInfo(p).Length).First();

            foreach (var p in new[]
            {
                @"C:\Windows\Fonts\simhei.ttf",
                @"C:\Windows\Fonts\Deng.ttf",
                @"C:\Windows\Fonts\simkai.ttf",
                @"C:\Windows\Fonts\simfang.ttf",
                @"C:\Windows\Fonts\simsunb.ttf"
            })
            {
                if (File.Exists(p)) return p;
            }
            return null;
        }

        static TMP_FontAsset BuildCJKFont()
        {
            string ttf = FindTTF();
            if (ttf == null)
            {
                Log.LogWarning("找不到可用的中文 TTF/OTF 字体");
                return null;
            }
            Log.LogInfo("中文字体文件：" + ttf);

            Font font = null;
            try
            {
                font = new Font();
                Font.Internal_CreateFontFromPath(font, ttf);
                Log.LogInfo("已从 TTF 建出 Font 对象");
            }
            catch (Exception e)
            {
                Log.LogWarning("Internal_CreateFontFromPath 不可用：" + e.Message);
                font = null;
            }

            if (font == null) return null;

            TMP_FontAsset fa = null;
            try
            {
                fa = TMP_FontAsset.CreateFontAsset(
                    font, 64, 9,
                    UnityEngine.TextCore.LowLevel.GlyphRenderMode.SDFAA,
                    2048, 2048,
                    AtlasPopulationMode.Dynamic, true);
            }
            catch (Exception e)
            {
                Log.LogWarning("CreateFontAsset(多参) 失败：" + e.Message);
            }
            if (fa == null)
            {
                try { fa = TMP_FontAsset.CreateFontAsset(font); }
                catch (Exception e) { Log.LogWarning("CreateFontAsset(单参) 失败：" + e.Message); }
            }
            if (fa == null)
            {
                Log.LogError("生成中文 TMP 字体失败，界面可能还是方块");
                return null;
            }

            try { fa.name = "HanhuaTTF"; } catch { }
            Log.LogInfo("中文 TMP 字体已生成（动态图集，按需出字）");
            return fa;
        }

        static int Inject(TMP_FontAsset font)
        {
            int patched = 0;

            try
            {
                var list = TMP_Settings.fallbackFontAssets;
                if (list != null && !Contains(list, font))
                {
                    list.Add(font);
                    Log.LogInfo("已加入 TMP_Settings 后备字体表");
                }
            }
            catch (Exception e) { Log.LogWarning("写 TMP_Settings 失败：" + e.Message); }

            try
            {
                var fonts = Resources.FindObjectsOfTypeAll(Il2CppType.Of<TMP_FontAsset>());
                if (fonts != null)
                {
                    for (int i = 0; i < fonts.Length; i++)
                    {
                        var fa = fonts[i]?.TryCast<TMP_FontAsset>();
                        if (fa == null || fa.Pointer == font.Pointer) continue;
                        var table = fa.fallbackFontAssetTable;
                        if (table == null)
                        {
                            table = new Il2CppSystem.Collections.Generic.List<TMP_FontAsset>();
                            fa.fallbackFontAssetTable = table;
                        }
                        if (!Contains(table, font))
                        {
                            table.Add(font);
                            patched++;
                        }
                    }
                }
            }
            catch (Exception e) { Log.LogWarning("遍历字体资源失败：" + e.Message); }

            return patched;
        }

        static bool Contains(Il2CppSystem.Collections.Generic.List<TMP_FontAsset> list, TMP_FontAsset font)
        {
            for (int i = 0; i < list.Count; i++)
            {
                var cur = list[i];
                if (cur != null && cur.Pointer == font.Pointer) return true;
            }
            return false;
        }
    }
}
