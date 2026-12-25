using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;

namespace GanyuChat {
    // Consume only new top-level turn boundaries from this one locally stored conversation.
    // There is no shell invocation, network request, file write, historical replay or scan.
    internal sealed class SessionEvents : IDisposable {
        // Opt in to one local conversation. Never enumerate the user's sessions.
        internal static readonly string CurrentPath=ConfiguredFile();
        internal static string ThreadId {
            get {return CurrentPath==null ? "unbound" :
                Path.GetFileNameWithoutExtension(CurrentPath).Substring(Path.GetFileNameWithoutExtension(CurrentPath).Length-36).ToLowerInvariant();}
        }
        static string ConfiguredFile(){
            try{
                string p=Environment.GetEnvironmentVariable("GANYU_CODEX_SESSION");
                if(String.IsNullOrWhiteSpace(p))p=File.ReadAllText(
                    Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"codex-session.local.txt"));
                p=p.Trim();
                if(!Regex.IsMatch(p,@"^[a-zA-Z]:[\\/]") ||
                   !Regex.IsMatch(Path.GetFileName(p),@"^rollout-.*-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\.jsonl$",RegexOptions.IgnoreCase))return null;
                return Path.GetFullPath(p);
            }catch(Exception){return null;}
        }
        static readonly Regex header=new Regex(
            @"^\{""timestamp"":""[^""]{1,48}"",(?:""ordinal"":\d+,)?""type"":""event_msg"",""payload"":\{""type"":""(task_started|task_complete|turn_aborted)""",
            RegexOptions.CultureInvariant);
        static readonly UTF8Encoding utf8=new UTF8Encoding(false,true);
        readonly string path;
        readonly Action<MessageEvent> offer;
        readonly Thread thread;
        readonly ManualResetEvent shutdown=new ManualResetEvent(false);
        public volatile string Status="starting";
        public int Count;
        public SessionEvents(string file,Action<MessageEvent> publish){
            if(String.IsNullOrEmpty(file)){Status="unbound";return;}
            path=file;
            offer=publish;
            thread=new Thread(Watch){IsBackground=true,Name="Ganyu current conversation"};
            thread.Start();
        }
        static string Field(Dictionary<string,object> row,string key){
            object value;
            return row.TryGetValue(key,out value)?value as string:null;
        }
        internal static MessageEvent Parse(byte[] bytes,int length){
            if(length<48 || !header.IsMatch(Encoding.ASCII.GetString(bytes,0,Math.Min(length,256))))return null;
            try{
                var root=new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(utf8.GetString(bytes,0,length));
                if(Field(root,"type")!="event_msg") return null;
                var p=(Dictionary<string,object>)root["payload"];
                string turn=Field(p,"turn_id"),parent=Field(p,"root_turn_id");
                if(String.IsNullOrWhiteSpace(turn)||turn.Length>128||(!String.IsNullOrEmpty(parent)&&turn!=parent))return null;
                string type=Field(p,"type"),text="";
                if(type=="task_complete"){
                    text=Field(p,"last_agent_message");
                    if(String.IsNullOrWhiteSpace(text))return null;
                    if(text.Length>32768)text=text.Substring(0,32768);
                }else if(type!="task_started" && type!="turn_aborted")return null;
                return new MessageEvent{type=type=="task_started"?"UserPromptSubmit":type=="task_complete"?"Stop":"Interrupt",
                    turn=turn,text=text,source="session"};
            }catch{return null;}
        }
        void Watch(){
            var part=new byte[16384];
            var line=new byte[512*1024];
            int n=0;
            bool skip=false;
            long offset=-1;
            while(!shutdown.WaitOne(0)){
                try{
                    using(var file=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete,16384,FileOptions.SequentialScan)){
                        if(offset<0 || offset>file.Length){offset=file.Length;n=0;skip=false;}
                        file.Position=offset;
                        Status="ready";
                        while(!shutdown.WaitOne(0)){
                            if(file.Length<offset){offset=file.Length;file.Position=offset;n=0;skip=false;}
                            int count=file.Read(part,0,part.Length);
                            if(count==0){shutdown.WaitOne(45);continue;}
                            for(int i=0;i<count;i++){
                                if(part[i]==10){
                                    if(!skip){
                                        var ev=Parse(line,n);
                                        if(ev!=null){Interlocked.Increment(ref Count);offer(ev);}
                                    }
                                    Array.Clear(line,0,n);
                                    n=0;skip=false;
                                }else if(!skip){
                                    if(n==line.Length)skip=true;
                                    else{
                                        line[n++]=part[i];
                                        if(n==256 && !header.IsMatch(Encoding.ASCII.GetString(line,0,n)))skip=true;
                                    }
                                }
                            }
                            offset+=count;
                        }
                    }
                }catch(FileNotFoundException){Status="missing";}
                catch(DirectoryNotFoundException){Status="missing";}
                catch(UnauthorizedAccessException){Status="unavailable";}
                catch(IOException){Status="retry";}
                if(shutdown.WaitOne(1000))return;
            }
        }
        public void Dispose(){shutdown.Set();if(thread==null||thread.Join(1000))shutdown.Dispose();}
    }
}
