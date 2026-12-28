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
        // Explicit auto mode; without the local flag retain the existing pinned mode.
        internal static readonly bool Follow=File.Exists(Path.Combine(
            AppDomain.CurrentDomain.BaseDirectory,"codex-follow.local.flag"));
        internal static readonly string CurrentPath=Follow?null:ConfiguredFile();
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
        string path;
        readonly Func<string> select;
        public bool Automatic {get{return select!=null;}}
        public volatile int Version;
        public volatile string Selected;
        public volatile bool DotEnabled=true;
        public volatile string DotState="waiting";
        public int DotCount,DotContinuations;
        public volatile string DotStage="no-view";
        public int DotSamples,DotTurns;
        internal int ViewSamples,ViewTurns,ViewBatches,ViewTyping,ViewNoSelf,ViewUnconfirmed;
        internal Func<DotFrame> ReadDot=DotAccessibility.Snapshot;
        DotMonitor dot;
        long sampleAt;
        int failures;
        long refreshAt;
        readonly System.Diagnostics.Stopwatch clock=System.Diagnostics.Stopwatch.StartNew();
        readonly Action<MessageEvent> offer;
        readonly Thread thread;
        readonly ManualResetEvent shutdown=new ManualResetEvent(false);
        public volatile string Status="starting";
        public int Count;
        public SessionEvents(string file,Action<MessageEvent> publish,Func<string> selection=null){
            select=selection;
            if(!Automatic && String.IsNullOrEmpty(file)){Status="unbound";return;}
            path=Automatic?null:file;
            offer=publish;
            thread=new Thread(Watch){IsBackground=true,Name="Ganyu current conversation"};
            thread.Start();
        }
        // A switch invalidates events already queued from the previous file,
        // even when the user quickly visits A, B and A again.
        bool Refresh(bool force=false){
            if(!Automatic||(!force && clock.ElapsedMilliseconds<refreshAt))return false;
            string next=null;
            try{
                lock(select)next=select();
                if(!DotEnabled && IsDot(next))next=null;
                if(next==null)Status="waiting";
            }catch(Exception){
                Status="route-unavailable";
            }
            refreshAt=clock.ElapsedMilliseconds+160;
            if(!IsDot(next))DotState=DotEnabled?"waiting":"off";
            if(String.Equals(next,path,StringComparison.OrdinalIgnoreCase))return false;
            if(next!=null)Status="switching";
            Selected=null;
            path=next;
            Version++; // Only the watcher writes this counter.
            dot=null;
            if(IsDot(next)){
                Selected=next;
                dot=new DotMonitor();
                DotStage="no-view";
                ViewSamples=ViewTurns=ViewBatches=ViewTyping=ViewNoSelf=ViewUnconfirmed=0;
                sampleAt=clock.ElapsedMilliseconds+180;
                failures=0;
                Status="dot";
                DotState="waiting";
            }else if(next!=null){
                string name=Path.GetFileNameWithoutExtension(next);
                Selected=name.Substring(name.Length-36).ToLowerInvariant();
            }
            return true;
        }
        public bool Accept(MessageEvent data){
            if(!Automatic)return true;
            int v=Version;
            if(Status!="ready" || Selected==null || IsDot(Selected) || data.session!=Selected)return false;
            // A hook may arrive between two route polls. Confirm the sender
            // still owns the selected route before it reaches the audio queue.
            try{
                lock(select)if(!String.Equals(select(),path,StringComparison.OrdinalIgnoreCase))return false;
            }catch(Exception){return false;}
            data.Version=v;
            return v==Version;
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
        static bool IsDot(string source){
            return source!=null && source.StartsWith("dot:",StringComparison.Ordinal);
        }
        void WatchDot(){
            if(!DotEnabled){Refresh(true);return;}
            if(clock.ElapsedMilliseconds<sampleAt){shutdown.WaitOne(55);return;}
            MessageEvent message=null;
            try{
                var frame=ReadDot();
                if(!DotEnabled || shutdown.WaitOne(0) || Refresh(true))return;
                if(frame==null)failures++;else failures=0;
                if(frame!=null){
                    Interlocked.Increment(ref DotSamples);
                    ViewSamples++;
                    if(frame.Typing)ViewTyping++;
                    if(frame.User==null)ViewNoSelf++;
                }
                message=dot.Update(frame,clock.ElapsedMilliseconds);
            }catch(Exception){
                failures++;
                if(dot!=null)dot.Update(null,clock.ElapsedMilliseconds);
            }
            if(dot==null)return;
            DotStage=failures>=3?"unavailable":dot.Stage;
            if(DotStage=="unconfirmed")ViewUnconfirmed++;
            DotState=failures>=3?"unavailable":dot.Generating?"generating":failures==0?"tracking":"waiting";
            sampleAt=clock.ElapsedMilliseconds+(failures>=3?1000:dot.Generating?200:440);
            if(message==null || !DotEnabled || shutdown.WaitOne(0) || Refresh(true))return;
            message.session=Selected;
            message.Version=Version;
            if(message.type=="Stop")Interlocked.Increment(ref DotCount);
            if(message.type=="UserPromptSubmit")Interlocked.Increment(ref DotTurns);
            if(message.type=="Continue")Interlocked.Increment(ref DotContinuations);
            if(message.type=="UserPromptSubmit")ViewTurns++;
            if(message.type=="Stop" || message.type=="Continue")ViewBatches++;
            Interlocked.Increment(ref Count);
            offer(message);
        }
        void Watch(){
            var part=new byte[16384];
            var line=new byte[512*1024];
            int n=0;
            bool skip=false;
            long offset=-1;
            while(!shutdown.WaitOne(0)){
                try{
                    if(Refresh()){offset=-1;n=0;skip=false;}
                    if(path==null){shutdown.WaitOne(85);continue;}
                    if(dot!=null){WatchDot();continue;}
                    using(var file=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete,16384,FileOptions.SequentialScan)){
                        if(offset<0 || offset>file.Length){offset=file.Length;n=0;skip=false;}
                        file.Position=offset;
                        Status="ready";
                        while(!shutdown.WaitOne(0)){
                            if(Refresh()){offset=-1;n=0;skip=false;break;}
                            if(file.Length<offset){offset=file.Length;file.Position=offset;n=0;skip=false;}
                            int count=file.Read(part,0,part.Length);
                            if(count==0){shutdown.WaitOne(45);continue;}
                            for(int i=0;i<count;i++){
                                if(part[i]==10){
                                    if(!skip){
                                        var ev=Parse(line,n);
                                        if(ev!=null){
                                            if(Refresh(true)){offset=-1;n=0;skip=false;break;}
                                            ev.session=Selected;
                                            ev.Version=Version;
                                            Interlocked.Increment(ref Count);
                                            offer(ev);
                                        }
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
                            if(offset<0)break;
                            offset+=count;
                        }
                    }
                    if(offset<0)continue;
                }catch(FileNotFoundException){Status="missing";}
                catch(DirectoryNotFoundException){Status="missing";}
                catch(UnauthorizedAccessException){Status="unavailable";}
                catch(IOException){Status="retry";}
                if(shutdown.WaitOne(Automatic?180:1000))return;
            }
        }
        public void Dispose(){shutdown.Set();if(thread==null||thread.Join(1000))shutdown.Dispose();}
    }
}
