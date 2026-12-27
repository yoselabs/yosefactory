// YoseFactory probe: lives at Assets/YoseFactoryProbe/Editor/YoseProbe.cs in a Unity project (the factory copies it into a slot).
// UNTESTED against a real Editor until confirm.py has run on a Mac (its Q8 exercises Ready and Shot).
// Unity 6.x Editor APIs only. Every entry point is started with -executeMethod and reads its own -yose* arguments.
//
//   -executeMethod YoseFactory.Probe.Ready    -yoseNonce <nonce> -yoseOut <abs json path>
//   -executeMethod YoseFactory.Probe.Shot     [-yoseScene <asset path>] -yoseOut <abs png path> [-yoseSize 1280x720]
//   -executeMethod YoseFactory.Probe.Validate -yosePaths <file, one asset path per line> -yoseOut <abs json path> [-yoseNonce <nonce>]
//
// Unity runs -executeMethod only after scripts compiled, so a Ready file carrying the caller's nonce proves this launch
// got through import and compile. Exit codes: 1 an exception, 4 no camera or no graphics device (Shot).
#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;

namespace YoseFactory
{
    public static class Probe
    {
        public static void Ready()
        {
            try
            {
                AssetDatabase.Refresh();
                string json = "{\"nonce\": " + Quote(Arg("-yoseNonce")) +
                    ", \"editor\": " + Quote(Application.unityVersion) +
                    ", \"target\": " + Quote(EditorUserBuildSettings.activeBuildTarget.ToString()) +
                    ", \"compiling\": " + Bool(EditorApplication.isCompiling) +
                    ", \"failed\": " + Bool(EditorUtility.scriptCompilationFailed) + "}";
                WriteAtomic(Required("-yoseOut"), Encoding.UTF8.GetBytes(json));
            }
            catch (Exception e) { Fail(e); }
        }

        public static void Shot()
        {
            try
            {
                string output = Required("-yoseOut");
                string scene = Arg("-yoseScene");
                if (!string.IsNullOrEmpty(scene)) EditorSceneManager.OpenScene(scene, OpenSceneMode.Single);
                if (SystemInfo.graphicsDeviceType == GraphicsDeviceType.Null)
                {
                    Debug.LogError("YoseProbe.Shot: no graphics device (started with -nographics?)");
                    EditorApplication.Exit(4);
                    return;
                }
                Camera camera = Camera.main;
                if (camera == null) camera = UnityEngine.Object.FindFirstObjectByType<Camera>();
                if (camera == null)
                {
                    Debug.LogError("YoseProbe.Shot: no camera in the open scene");
                    EditorApplication.Exit(4);
                    return;
                }
                int width = 1280, height = 720;
                string[] size = (Arg("-yoseSize") ?? "").Split('x');
                if (size.Length == 2) { int.TryParse(size[0], out width); int.TryParse(size[1], out height); }
                if (width <= 0 || height <= 0) { width = 1280; height = 720; }

                RenderTexture target = new RenderTexture(width, height, 24, RenderTextureFormat.ARGB32);
                RenderTexture before = RenderTexture.active;
                RenderTexture cameraBefore = camera.targetTexture;
                Texture2D image = new Texture2D(width, height, TextureFormat.RGB24, false);
                try
                {
                    camera.targetTexture = target;
                    camera.Render();
                    RenderTexture.active = target;
                    image.ReadPixels(new Rect(0, 0, width, height), 0, 0);
                    image.Apply();
                    WriteAtomic(output, image.EncodeToPNG());
                }
                finally
                {
                    camera.targetTexture = cameraBefore;
                    RenderTexture.active = before;
                    UnityEngine.Object.DestroyImmediate(image);
                    target.Release();
                    UnityEngine.Object.DestroyImmediate(target);
                }
            }
            catch (Exception e) { Fail(e); }
        }

        public static void Validate()
        {
            try
            {
                StringBuilder assets = new StringBuilder();
                int total = 0;
                foreach (string line in File.ReadAllLines(Required("-yosePaths")))
                {
                    string path = line.Trim();
                    int missing;
                    if (path.EndsWith(".prefab", StringComparison.OrdinalIgnoreCase))
                    {
                        GameObject root = PrefabUtility.LoadPrefabContents(path);
                        try { missing = Missing(root); }
                        finally { PrefabUtility.UnloadPrefabContents(root); }
                    }
                    else if (path.EndsWith(".unity", StringComparison.OrdinalIgnoreCase))
                    {
                        missing = 0;
                        var opened = EditorSceneManager.OpenScene(path, OpenSceneMode.Single);
                        foreach (GameObject root in opened.GetRootGameObjects()) missing += Missing(root);
                    }
                    else continue;
                    total += missing;
                    if (assets.Length > 0) assets.Append(", ");
                    assets.Append("{\"path\": " + Quote(path) + ", \"missing\": " + missing + "}");
                }
                string json = "{\"nonce\": " + Quote(Arg("-yoseNonce")) + ", \"assets\": [" + assets + "], \"total_missing\": " + total + "}";
                WriteAtomic(Required("-yoseOut"), Encoding.UTF8.GetBytes(json));
            }
            catch (Exception e) { Fail(e); }
        }

        static int Missing(GameObject root)
        {
            int count = 0;
            foreach (Transform child in root.GetComponentsInChildren<Transform>(true))
                count += GameObjectUtility.GetMonoBehavioursWithMissingScriptCount(child.gameObject);
            return count;
        }

        static string Arg(string name)
        {
            string[] args = Environment.GetCommandLineArgs();
            for (int i = 0; i + 1 < args.Length; i++)
                if (args[i] == name) return args[i + 1];
            return null;
        }

        static string Required(string name)
        {
            string value = Arg(name);
            if (string.IsNullOrEmpty(value)) throw new ArgumentException("YoseProbe: missing " + name);
            return value;
        }

        // Written beside the target and moved into place, so a reader never sees half a file.
        static void WriteAtomic(string path, byte[] bytes)
        {
            string folder = Path.GetDirectoryName(path);
            if (!string.IsNullOrEmpty(folder)) Directory.CreateDirectory(folder);
            string partial = path + ".partial";
            File.WriteAllBytes(partial, bytes);
            if (File.Exists(path)) File.Delete(path);
            File.Move(partial, path);
        }

        static void Fail(Exception e)
        {
            Debug.LogException(e);
            EditorApplication.Exit(1);
        }

        static string Bool(bool value) { return value ? "true" : "false"; }

        static string Quote(string value)
        {
            if (value == null) return "null";
            StringBuilder text = new StringBuilder("\"");
            foreach (char c in value)
            {
                if (c == '"' || c == '\\') text.Append('\\').Append(c);
                else if (c < ' ') text.Append("\\u").Append(((int)c).ToString("x4"));
                else text.Append(c);
            }
            return text.Append('"').ToString();
        }
    }
}
#endif
