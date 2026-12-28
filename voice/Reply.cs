using System;
using System.Collections.Generic;
using System.Text;
using System.Text.RegularExpressions;

namespace GanyuChat
{
    internal static class Reply
    {
        internal const int Limit = 640;
        const int Chunk = 36;
        const RegexOptions Options = RegexOptions.IgnoreCase | RegexOptions.CultureInvariant;
        static readonly TimeSpan Timeout = TimeSpan.FromMilliseconds(180);

        static string Sub(string text, string pattern, string replace = " ")
        {
            return Regex.Replace(text, pattern, replace, Options, Timeout);
        }

        static bool Has(string text, string pattern)
        {
            return Regex.IsMatch(text, pattern, Options, Timeout);
        }

        // A local heuristic only. Never interpret reply text as commands or SSML.
        public static string Mood(string text)
        {
            if (String.IsNullOrWhiteSpace(text)) return "neutral";
            if (text.Length > 2048) text = text.Substring(0, 2048);
            if (Has(text, @"失败|报错|出错|错误|异常|未能|无法|警告|注意|风险|抱歉|遗憾|故障|修复中|请勿|(?:未|没有|没能)(?:成功|完成|通过)|\b(error|failed|warning)\b"))
                return "focused";
            if (Has(text, @"你好|早安|晚安|好呀|欢迎|好消息|顺利|成功|已完成|完成了|做好了|修好了|已修复|已更新|通过了|已通过|可以了|太好了|恭喜|开心|谢谢|喜欢|没问题|\b(done|success|thanks|great)\b"))
                return "warm";
            return "neutral";
        }

        static string Plain(string input)
        {
            string s = input.Length > 32768 ? input.Substring(0, 32768) : input;
            s = s.Replace("\r\n", "\n").Replace('\r', '\n');
            s = Sub(s, @"[\p{Cf}\uFE0E\uFE0F]", "");
            s = Sub(s, @"(?s)<!--.*?(?:-->|\z)|<(think|analysis|script|style|details|system|developer|tool_call)\b[^>]*>.*?(?:</\1\s*>|\z)|\uE200.*?(?:\uE201|\z)");
            s = Sub(s, @"(?ms)^[ \t>]*(`{3,}|~{3,})[^\n]*\n.*?(?:^[ \t>]*\1[ \t]*(?:\n|\z)|\z)", "\n");
            s = Sub(s, @"(?m)^[ \t]*(?:::|`{3,}|~{3,}|\[[^\]\n]{1,100}\]:|\[//\]:).*$", "");
            s = Sub(s, @"!\[[^\]\n]{0,200}\]\((?:[^()\n]|\([^()\n]*\))*\)");
            s = Sub(s, @"\[([^\]\n]{0,200})\]\((?:[^()\n]|\([^()\n]*\))*\)", "$1");
            s = Sub(s, @"\[(.{1,120}?)\]\[[^\]\n]{0,100}\]", "$1");
            s = Sub(s, @"<[^<>\n]{1,400}>|&(?:nbsp|lt|gt|amp|quot|#\d+);");
            s = Sub(s, @"`([+-]?\d+(?:\.\d+)?%?)`", "$1");
            s = Sub(s, @"`+[^`\n]*(?:`+|(?=\n)|\z)");
            s = Sub(s, @"(?:https?://|www\.|file:/+|sandbox:/|mailto:|ftp://|plugin://|app://)[^\s<>，。！？、；]+");
            s = Sub(s, @"(?<![a-z0-9_.@-])(?:[a-z0-9-]+\.)+(?:com|cn|org|net|io|dev|app|ai|tv|me|co|cc|gov|edu)(?![a-z0-9-])(?::\d{1,5})?(?:[/?#][^\s<>，。！？、；)）]*)?");
            s = Sub(s, @"(?:[a-z]:[\\/]|\\\\|(?<![\w/])(?:\.\.?|~)?/(?:usr|bin|opt|var|home|etc|tmp|mnt|Users|private|data)/)[^\n，。！？、；]*");
            s = Sub(s, @"(?<![a-z0-9_.+-])[a-z0-9_.+-]+@[a-z0-9.-]+\.[a-z]{2,}|(?<![a-z0-9_])(?:sk-|gh[pousr]_|github_pat_|AIza)[a-z0-9_-]{8,}|[a-z0-9_+./=-]{32,}");
            s = Sub(s, @"(?s)-----BEGIN [^-\n]*PRIVATE KEY-----.*?(?:-----END [^-\n]*PRIVATE KEY-----|\z)");
            // Remove the complete field or line, including values marked up in bold.
            s = Sub(s, @"(?m)^.*(?:(?:api[ _-]?key|secret|password|authorization|cookie|(?:access[_ -]?)?token|密钥|密码|验证码|令牌|口令)[""'* \t]*(?:[=:：]|是|为)|\bbearer[ \t]+\S+).*$", "");
            s = Sub(s, @"(?m)^[ \t>]*(?:[$#]\s*(?:git|npm|node|python|pip|cd|curl)\b|PS[ >]|(?:git|npm|npx|node|python\d*|pip|curl|powershell|pwsh|sudo|cmd\.exe)[ \t]+[a-z0-9_./\\-]|(?:Get|Set|Invoke|Remove|Start|Stop|New|Copy)-[a-z]|(?:const|var|let|function|import|return|class|def)\s+|[{}\[\]]\s*$).*$", "");
            s = Sub(s, @"(?m)^[ \t>#*•]*(?:[+\-][ \t]+|\d{1,3}[.)、][ \t]+)", "");
            s = Sub(s, @"[\p{Cs}\p{Co}\u2600-\u27BF*_#~>\[\]{}]|-{3,}");
            s = Sub(s, @"[ \t]*[|｜][ \t]*", "，");
            s = Sub(s, @"[ \t]+", " ");
            s = Sub(s, @"[，、：][ ]*(?=[，、。！？；])|[（(][ ]*[)）]", "");
            s = Sub(s, @"[ ]+(?=[，、。！？；])", "");
            var output = new StringBuilder();
            foreach (string raw in s.Split('\n'))
            {
                string line = raw.Trim(' ', '、', '，', ',', '：', ':', '；', ';', '·', '—');
                if (!Has(line, @"[\p{L}\p{N}]")) continue;
                if (output.Length > 0 && "。！？!?.；;".IndexOf(output[output.Length - 1]) < 0)
                    output.Append('。');
                output.Append(line);
                if (output.Length >= Limit) break;
            }
            return output.ToString();
        }

        // Check both versions of the entire line before extracting a suffix.
        // A secret field must never lose its label through prefix removal.
        internal static string Expansion(string before,string after)
        {
            try
            {
                string prefix = Plain(before), full = Plain(after);
                if (!full.StartsWith(prefix, StringComparison.Ordinal)) return null;
                return full.Substring(prefix.Length).TrimStart(' ', '。', '，', '！', '？', '.', ',', '!', '?');
            }
            catch (RegexMatchTimeoutException) { return null; }
        }

        public static string[] Sentences(string markdown, int limit = Limit)
        {
            if (String.IsNullOrWhiteSpace(markdown)) return new string[0];
            string s;
            try { s = Plain(markdown); }
            catch (RegexMatchTimeoutException) { return new string[0]; }
            var result = new List<string>();
            int start = 0, end = Math.Min(s.Length, Math.Min(limit, Limit));
            while (start < end)
            {
                int next = Math.Min(start + Chunk, end);
                if (next < s.Length)
                {
                    int sentence = -1, pause = -1, early = -1;
                    for (int i = start + 4; i < next; i++)
                    {
                        char c = s[i];
                        if ("。！？!?；;".IndexOf(c) >= 0 || (c == '.' && Char.IsWhiteSpace(s[i+1])))
                        {
                            if (i < start + 10) early = i + 1;
                            else sentence = i + 1;
                        }
                        else if (i >= start + 10 && "，、,：: ".IndexOf(c) >= 0 && !(Char.IsDigit(s[i-1]) && Char.IsDigit(s[i+1])))
                            pause = i + 1;
                    }
                    if (sentence > 0 || pause < 0 && early > 0)
                    {
                        int stop = sentence > 0 ? sentence : early;
                        while (stop < next && "”’）】」』!?！？".IndexOf(s[stop]) >= 0) stop++;
                        next = stop;
                    }
                    else if (pause > 0) next = pause;
                    else
                    {
                        int i = next;
                        bool token = IsWord(s[i]) || (Char.IsDigit(s[i-1]) && ".,%:-/".IndexOf(s[i]) >= 0);
                        while (token && i > start && (IsWord(s[i-1]) || ".,:-/".IndexOf(s[i-1]) >= 0)) i--;
                        if (i > start) next = i;
                        if (next == start + Chunk && end - next < 6 && end == s.Length &&
                            !IsWord(s[next-6]) && !IsWord(s[next-7])) next -= 6;
                    }
                }
                string part = s.Substring(start, next-start).Trim();
                if (part.Length > 0 && Has(part, @"[\p{L}\p{N}]")) result.Add(part);
                start = next;
                if (end < s.Length && end - start < 20) break;
            }
            return result.ToArray();
        }

        static bool IsWord(char c)
        {
            return c < 128 && Char.IsLetterOrDigit(c);
        }
    }
}
