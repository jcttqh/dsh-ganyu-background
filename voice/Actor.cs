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
        string active,reading;
        string[] pending;
        long since,next;
        int activeView; // -1 Codex, 0 background, positive Harness focus generation
        public string Owner {get{return activeView<0?"codex":activeView>0?"harness":"none";}}
        public Actor(bool silent,string testSession=null,Speech testVoice=null){
            Voice=testVoice??new Speech(silent);
            Input=new Bridge(silent,testSession);
        }
        void Set(string mode,string mood){
            Mode=mode;Mood=mood;since=clock.ElapsedMilliseconds;
            next=0;
        }
        public void Cancel(){
            pending=null;
            Voice.Stop();
            Result="stopped";
            Set("idle","neutral");
        }
        public void SelectQuality(string quality){
            if(quality==Voice.Selected && !Voice.Fallback && Voice.State!="error")return;
            Cancel();
            Voice.Select(quality);
            if(!Muted&&!Disabled)Voice.Prepare();
            if(!String.IsNullOrEmpty(active)){Set("thinking","focused");Result="thinking";}
        }
        void Mark(string turn){
            if(String.IsNullOrEmpty(turn) || completed.Contains(turn))return;
            completed.Enqueue(turn);
            if(completed.Count>32)completed.Dequeue();
        }
        void Handle(MessageEvent e,bool visible){
            if(e.type=="Stop" && String.IsNullOrWhiteSpace(e.text))return;
            if(String.IsNullOrEmpty(e.turn)) {
                if(e.type!="Interrupt" && String.IsNullOrEmpty(active))return;
                e.turn=active;
            }
            if(!String.IsNullOrEmpty(e.turn) && completed.Contains(e.turn) && !(e.type=="Interrupt" && e.turn==reading))return;
            if(e.type=="UserPromptSubmit" && active==e.turn)return;
            if(e.type!="UserPromptSubmit" && !String.IsNullOrEmpty(e.turn) && !String.IsNullOrEmpty(active) && active!=e.turn)return;
            Origin=e.source??"unknown";
            Last=e.type;
            if(e.type=="UserPromptSubmit"){
                if(active!=e.turn)Mark(active);
                active=e.turn;reading=null;
                Cancel(); Set("thinking","focused");
                Result="thinking";
                if(!Muted&&!Disabled)Voice.Prepare();
                return;
            }
            Mark(e.turn ?? active); active=null;
            Cancel();
            reading=null;
            if(e.type!="Stop" || Disabled) return;
            reading=e.turn;
            try {
                var sentences=Reply.Sentences(e.text??"");
                string mood=Reply.Mood(String.Join(" ",sentences));
                if(sentences.Length>0 && !Muted) {
                    pending=sentences;
                    Result=visible?"preparing":"waiting";
                    Set("thinking",mood);
                } else {Result=Muted?"muted":"filtered";Set("done",mood);}
            } catch(RegexMatchTimeoutException) { Result="filtered";Set("done","neutral"); }
        }
        public void Preview() {
            Cancel();
            Origin="preview";
            if(!Muted) {
                pending=new[]{"你好呀，我是甘雨。今天的工作，也让我来帮忙吧。"};
                Set("thinking","warm");
            } else Set("done","warm");
        }
        // A focus change retires the entire old queue, even during synthesis.
        // No pending text from a hidden window is replayed when it returns.
        public void Route(bool codex,bool harness,HarnessLink link,object meter,bool preview) {
            int view=Disabled?0:codex?-1:harness?link.Focus:0;
            if(view!=activeView){
                Cancel(); active=null;reading=null;
                activeView=view;
                Result="idle";
            }
            MessageEvent e;
            while(Input.Events.TryDequeue(out e)) {
                if(view<0)Handle(e,true);
                else if(e.type=="Stop" || e.type=="Interrupt")Mark(e.turn);
            }
            while(link.Take(view,out e))Handle(e,true);
            if(preview && view!=0)Preview();
            Advance(view!=0,view>0?link:null,meter);
        }
        public void Step(bool visible) {
            MessageEvent e;
            while(Input.Events.TryDequeue(out e))Handle(e,visible);
            Advance(visible,null,null);
        }
        void Advance(bool visible,HarnessLink link,object meter) {
            long now=clock.ElapsedMilliseconds;
            if((Muted||Disabled) && (Voice.Busy||pending!=null))Cancel();
            if(!visible && Voice.Busy && Voice.Status=="playing"){Cancel(); Result="background";}
            if(!visible && (pending!=null || Voice.Busy) && now-since>60000){Cancel();Result="expired";}
            if(visible && pending!=null && (link!=null||Render.Status=="ready"||now-since>8500)) {
                Result="preparing";
                Voice.Start(pending);pending=null;
            }
            // Hidden windows may drain a cancelled request but must never start sound.
            if(visible||!Voice.Busy)Voice.Tick();
            if(Voice.Status=="playing" && Mode!="speaking"){Result="playing";Set("speaking",Mood);}
            if(Voice.Status=="loading" && Mode=="speaking"){Result="preparing";Set("thinking",Mood);}
            if(!Voice.Busy && (Mode=="speaking"||Mode=="thinking" && pending==null && Voice.Status=="error")){
                Result=Voice.Status=="error"?"voice_error":"finished";Set("done",Mood);
            }
            if(Mode=="done" && now-since>1700 || Mode=="thinking" && now-since>1200000) Set("idle","neutral");
            if(!visible || now<next || (link==null && Render.Status!="ready")) return;
            double nod=Mode=="speaking" && now-since<790 ? .68*Math.Pow(Math.Sin((now-since)*Math.PI/790),2):0;
            string pose=json.Serialize(new{type="dsh-ganyu-voice",mode=Mode,mood=Mood,
                mouth=Mode=="speaking"?Voice.Mouth:0,form=Mode=="speaking"?Voice.Form:0,nod=nod,
                question=Mode=="speaking" && Voice.Question,meter=meter});
            if(link!=null?link.Send(activeView,pose):Render.Ask(pose)){
                if(Mode=="speaking"){TalkFrames++; if(Voice.Mouth>.18)MouthFrames++;}
                int period=Mode=="speaking"?38:Mode=="idle"?110:Mode=="thinking"?82:55;
                next=now+period;
            }
        }
        public void Dispose(){ Input.Dispose(); Voice.Dispose(); Render.Dispose(); }
    }
}
