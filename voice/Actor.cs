using System;
using System.Diagnostics;
using System.Collections.Generic;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

namespace GanyuChat {
    internal sealed class Actor : IDisposable {
        public readonly Speech Voice;
        public readonly Renderer Render=new Renderer();
        public readonly Bridge Input;
        public string Mode="idle", Mood="neutral", Last="none";
        public bool Muted, Disabled=false;
        public string Origin="none",Result="idle";
        public long MouthFrames=0,TalkFrames=0;
        public bool Waiting {get {return pending!=null;}}
        public long Frames=0;
        readonly Queue<string> completed=new Queue<string>();
        readonly Stopwatch clock=Stopwatch.StartNew();
        readonly JavaScriptSerializer json=new JavaScriptSerializer();
        const int Codex=1, Harness=2;
        readonly string[] active=new string[3];
        readonly List<MessageEvent> batch=new List<MessageEvent>(12);
        string reading, dotTurn;
        int dotRemaining;
        string[] pending;
        long since,next,lastSpoken;
        int owner,view,binding,codexVersion;
        public string Owner {get{return owner==Codex?(Origin=="dot"?"dot":"codex"):owner==Harness?"harness":"none";}}
        bool greetingPending;
        public Actor(bool silent,string testSession=null,Speech testVoice=null,Func<string> selection=null,bool greetOnReady=false){
            greetingPending=greetOnReady;
            Voice=testVoice??new Speech(silent);
            Input=new Bridge(silent,testSession,selection);
        }
        void Set(string mode,string mood){
            Mode=mode;Mood=mood;since=clock.ElapsedMilliseconds;
            next=0;
        }
        public void Cancel(){
            pending=null;
            dotTurn=null;
            reading=null;
            owner=0;
            Voice.Stop();
            Result="stopped";
            Set("idle","neutral");
        }
        public void SetGameMode(bool enabled){
            if(Voice.GameMode==enabled)return;
            if(enabled)Cancel();
            Voice.SetGameMode(enabled,!Muted&&!Disabled);
        }
        public void SelectQuality(string quality){
            if(quality==Voice.Selected && !Voice.Fallback && Voice.State!="error")return;
            Cancel();
            Voice.Select(quality);
            if(!Muted&&!Disabled)Voice.Prepare();
            if(active[Codex]!=null || active[Harness]!=null){Set("thinking","focused");Result="thinking";}
        }
        void Mark(string turn){
            if(String.IsNullOrEmpty(turn) || completed.Contains(turn))return;
            completed.Enqueue(turn);
            if(completed.Count>128)completed.Dequeue();
        }
        void Handle(MessageEvent e){
            if(e.source=="dot" && Input.Local!=null && !Input.Local.DotEnabled)return;
            int source=e.source=="harness"?Harness:Codex;
            if(source==Codex && Input.Local!=null && Input.Local.Automatic &&
                (e.Version!=codexVersion || e.Version!=Input.Local.Version || e.session==null ||
                 e.session!=Input.Local.Selected))return;
            bool dot=e.source=="dot";
            if(e.type=="Stop" && !dot && String.IsNullOrWhiteSpace(e.text))return;
            string scope=source==Codex && Input.Local!=null && Input.Local.Automatic?e.session+"/":"";
            string key=String.IsNullOrEmpty(e.turn)?active[source]:source+"/"+scope+e.turn;
            if(e.type=="Interrupt" && key==null && owner==source)key=reading;
            if(key==null)return;
            if(e.type=="Interrupt"){
                Mark(key);
                if(key==dotTurn)dotTurn=null;
                if(active[source]==key)active[source]=null;
                if(owner==source && reading==key)Cancel();
                else if(owner==0 && Mode=="thinking" && active[Codex]==null && active[Harness]==null)Cancel();
                return;
            }
            bool more=dot && e.type=="Continue";
            if(more){
                if(key!=dotTurn || dotRemaining<=0 || (owner!=0 && reading!=key))return;
            }else if(completed.Contains(key))return;
            if(e.type=="UserPromptSubmit"){
                if(active[source]==key)return;
                if(source==Codex)dotTurn=null;
                Mark(active[source]);
                active[source]=key;
                if(Voice.GameMode)return;
                // Only a prompt from the speaker's own chat can interrupt it.
                if(owner!=0 && owner!=source)return;
                if(dotTurn==null)Cancel();
                Last=e.type;Origin=e.source??"unknown";
                Set("thinking","focused");
                Result="thinking";
                if(!Muted&&!Disabled)Voice.Prepare();
                return;
            }
            if(!more){
                if(e.type!="Stop" || (active[source]!=null && active[source]!=key))return;
                Mark(key);
                active[source]=null;
            }
            if(Voice.GameMode){Result="game_paused";return;}
            if(Disabled || e.Arrival<=lastSpoken)return;
            string[] sentences;
            string mood="neutral";
            try {
                sentences=Reply.Sentences(e.text,more?dotRemaining:Reply.Limit);
                if(sentences.Length>0)mood=Reply.Mood(String.Join(" ",sentences));
            } catch(RegexMatchTimeoutException) {sentences=new string[0];}
            // Filter before preemption: code-only or muted turns never take the channel.
            if(sentences.Length==0 || Muted){
                // A code-only or attachment bubble may precede ordinary speech.
                if(dot && !more && !Muted){dotTurn=key;dotRemaining=Reply.Limit;}
                if(owner==0){Result=Muted?"muted":"filtered";Set("done",mood);}
                return;
            }
            if(!more){
                Cancel();
                if(dot){dotTurn=key;dotRemaining=Reply.Limit;}
            }
            if(dot)foreach(string sentence in sentences)dotRemaining-=sentence.Length;
            lastSpoken=e.Arrival;
            // The cursor survives a natural finish, but never a cancel or a
            // newer accepted reply. Append without resetting playback.
            if(more && owner==source && reading==key){
                if(pending!=null){
                    int offset=pending.Length;
                    Array.Resize(ref pending,offset+sentences.Length);
                    Array.Copy(sentences,0,pending,offset,sentences.Length);
                }else Voice.Append(sentences);
                return;
            }
            owner=source;reading=key;
            Origin=e.source??"unknown";Last=e.type;
            pending=sentences;
            Result="preparing";
            Set("thinking",mood);
        }
        void GreetWhenReady(){
            if(!greetingPending)return;
            // A real reply or manual preview takes precedence over the startup cue.
            if(Voice.Played!=0 || pending!=null){greetingPending=false;return;}
            if(Muted || Disabled || Voice.GameMode || Voice.Busy || Mode!="idle" ||
               Voice.State!="standby" || Voice.Actual!="hq")return;
            greetingPending=false;
            Origin="startup";
            Result="preparing";
            pending=new[]{"你好呀，我是甘雨。我已经准备好了。"};
            Set("thinking","warm");
        }
        public void Preview() {
            if(Voice.GameMode)return;
            Cancel();
            Origin="preview";
            if(!Muted) {
                pending=new[]{"你好呀，我是甘雨。今天的工作，也让我来帮忙吧。"};
                Set("thinking","warm");
            }
        }
        // The visible window chooses a renderer. An accepted reply owns audio
        // until it finishes or is superseded, even with both windows minimized.
        public void Route(bool codex,bool harness,HarnessLink link,object meter,bool preview) {
            int selected=Input.Local==null?0:Input.Local.Version;
            if(Muted || Disabled || Voice.GameMode || (Input.Local!=null && !Input.Local.DotEnabled))dotTurn=null;
            if(selected!=codexVersion){
                dotTurn=null;
                bool pendingCodex=active[Codex]!=null;
                active[Codex]=null;
                if(owner==Codex || (pendingCodex && owner==0 && Mode=="thinking" && active[Harness]==null))Cancel();
                codexVersion=selected;
            }
            int bound=link==null?0:link.Focus;
            if(bound!=binding){
                Mark(active[Harness]);active[Harness]=null;
                if(owner==Harness || (owner==0 && Mode=="thinking" && active[Codex]==null))Cancel();
                binding=bound;
            }
            int target=Disabled?0:codex?-1:harness?bound:0;
            if(target!=view){view=target;next=0;}
            MessageEvent e;
            batch.Clear();
            while(Input.Events.TryDequeue(out e))batch.Add(e);
            if(link!=null)while(link.Take(bound,out e))batch.Add(e);
            if(batch.Count>1)batch.Sort((a,b)=>a.Arrival.CompareTo(b.Arrival));
            foreach(var message in batch)Handle(message);
            batch.Clear();
            if(preview && target!=0)Preview();
            GreetWhenReady();
            Advance(target!=0,target>0?link:null,meter);
        }
        public void Step(bool visible) {
            Route(visible,false,null,null,false);
        }
        void Advance(bool visible,HarnessLink link,object meter) {
            long now=clock.ElapsedMilliseconds;
            if((Muted||Disabled) && (Voice.Busy||pending!=null))Cancel();
            if(pending!=null) {
                Result="preparing";
                Voice.Start(pending);pending=null;
            }
            Voice.Tick();
            if(Voice.Status=="playing" && Mode!="speaking"){Result="playing";Set("speaking",Mood);}
            if(Voice.Status=="loading" && Mode=="speaking"){Result="preparing";Set("thinking",Mood);}
            if(!Voice.Busy && (Mode=="speaking" || Mode=="thinking" && Voice.Status=="error")){
                if(Voice.Status=="error")dotTurn=null;
                reading=null;owner=0;
                Result=Voice.Status=="error"?"voice_error":"finished";Set("done",Mood);
            }
            if(Mode=="done" && now-since>1700 || Mode=="thinking" && owner==0 && now-since>1200000) Set("idle","neutral");
            if(!visible || now<next || (link==null && Render.Status!="ready")) return;
            double nod=Mode=="speaking" && now-since<790 ? .68*Math.Pow(Math.Sin((now-since)*Math.PI/790),2):0;
            string pose=json.Serialize(new{type="dsh-ganyu-voice",mode=Mode,mood=Mood,
                mouth=Mode=="speaking"?Voice.Mouth:0,form=Mode=="speaking"?Voice.Form:0,nod=nod,
                question=Mode=="speaking" && Voice.Question,meter=meter});
            if(link!=null?link.Send(view,pose):Render.Ask(pose)){
                if(Mode=="speaking"){TalkFrames++; if(Voice.Mouth>.18)MouthFrames++;}
                int period=Mode=="speaking"?38:Mode=="idle"?110:Mode=="thinking"?82:55;
                next=now+period;
            }
        }
        public void Dispose(){ Input.Dispose(); Voice.Dispose(); Render.Dispose(); }
    }
}
