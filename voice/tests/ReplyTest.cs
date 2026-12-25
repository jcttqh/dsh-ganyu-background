namespace GanyuChat
{
    // Console-only checks with synthetic input. No audio or local chat data.
    public static class ReplyTest
    {
        static int checks;
        static string Read(string text) { return System.String.Join("", Reply.Sentences(text)); }

        static void Expect(bool ok, string label)
        {
            checks++;
            if (!ok) { System.Console.Error.WriteLine("Failed: " + label); System.Environment.Exit(1); }
        }

        public static void Main()
        {
            Expect(Reply.Sentences(null).Length == 0 && Read(" \t\n") == "", "empty input");
            Expect(Read("### **已完成**\r\n1. [使用说明](https://example.org/doc_(a))\r\n- 进度 `85.6%`。")
                == "已完成。使用说明。进度 85.6%。", "markdown and links");
            var numbers=Reply.Sentences("今天是 2026-12-25，报价 1,234.56 元，用了 36 个 token。");
            Expect(System.String.Join("", numbers).Replace(" ","") == "今天是2026-12-25，报价1,234.56元，用了36个token。"
                && System.Array.Exists(numbers, x=>x.Contains("1,234.56")) && System.Array.Exists(numbers, x=>x.Contains("2026-12-25")), "numbers");
            Expect(Read("-12.8%") == "-12.8%", "negative numbers");
            Expect(Read("开始。\n```js\nsample();\n```\n~~~\nprivate\n~~~\n结束。") == "开始。结束。", "code blocks");
            Expect(Read("结果。\n```sh\nprivate") == "结果。", "unfinished code block");
            Expect(Read("npm run private\nPS C:\\> private\nGet-Item private\n`echo private`\n完成。") == "完成。", "commands");
            Expect(Read("<!--private-->\n::marker{name=private}\n<think>private\nmore</think>\n[//]: # (private)\n完成。") == "完成。", "hidden metadata");
            Expect(Read("![private](https://example.org/private.jpg)\n[文档](file:///C:/private)\n参考 https://example.org/private\nC:\\Users\\private\\file.txt\n/tmp/private").IndexOf("private") < 0, "addresses");
            Expect(Read("请查看 bilibili.com/video/test?spm=sample，已完成。")=="请查看，已完成。", "bare URLs");
            Expect(Read("API_KEY=dummy\naccess_token: dummy\nAuthorization: Bearer dummy\n密码为dummy\n-----BEGIN PRIVATE KEY-----\ndummy\n-----END PRIVATE KEY-----\n完成。") == "完成。", "secret fields");
            Expect(Read("**密码**：dummy\n**API key** = dummy\n口令是 dummy") == "", "formatted secrets");
            Expect(Read("sk-dummy1234567890\nzh@example.org\n⚙️") == "", "key patterns and symbols");
            Expect(Read("| 版本 | 帧率 |\n|:---|---:|\n| v1 | 30 fps |") == "版本，帧率。v1，30 fps", "tables");
            string shortText = new System.String('甲', 34) + "。" + new System.String('乙', 50);
            string[] parts = Reply.Sentences(shortText);
            Expect(parts.Length == 3 && parts[0].Length == 35 && System.String.Join("", parts) == shortText, "sentence boundaries");
            Expect(Reply.Sentences("她说：“今天辛苦了。”" + new System.String('甲',40))[0] == "她说：“今天辛苦了。”", "closing quote");
            Expect(System.Array.Exists(Reply.Sentences(new System.String('甲',32)+"2026-12-25"+new System.String('乙',30)),
                s=>s.Contains("2026-12-25")), "keep a date whole across a chunk boundary");
            string longText = new System.String('字', 38000);
            parts = Reply.Sentences(longText);
            int total = 0;
            foreach (string part in parts) { Expect(part.Length <= 36 && part.Length > 0, "chunk size"); total += part.Length; }
            Expect(total <= 640 && total > 500, "length cap");
            Expect(Reply.Mood("你好，已完成。") == "warm" && Reply.Mood("欢迎！") == "warm", "warm");
            Expect(Reply.Mood("已更新，但网络出现异常。") == "focused", "priority");
            Expect(Reply.Mood("本次没有成功。") == "focused", "negation");
            Expect(Reply.Mood(null) == "neutral" && Reply.Mood("这里是正文。") == "neutral", "neutral");
            System.Console.WriteLine("Reply tests passed: " + checks);
        }
    }
}
