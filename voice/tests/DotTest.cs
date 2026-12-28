using System;
using System.IO;
using System.Threading;
using System.Diagnostics;
using System.Collections.Generic;

namespace GanyuChat {
    // Synthetic transcript and in-memory dialogue. No device playback or web access.
    class DotTest {
        static void Check(bool pass,string what){if(!pass)throw new Exception(what);}
        static DotNode Node(string classes,params DotNode[] kids){
            var n=new DotNode{Kind="Group",Classes=classes};
            n.Children.AddRange(kids);return n;
        }
        static DotNode Text(string text){return new DotNode{Kind="Text",Text=text};}
        static DotNode Row(string id,bool self,string text,bool actions=true){
            var body=Node("message-body",
                Node("sr-only",Text("Do not read authors")),
                Node("message-surface message-bubble-surface",Node("message-bubble",
                Node("Paragraph-kKnbIo markdown-prose-text",Text(text),
                     Node("code-block",Text("Do not read code")),
                     new DotNode{Kind="Button",Text="Do not read controls"}))));
            if(actions)body.Children.Add(Node("message-inline-actions message-inline-actions--orbit"));
            var row=Node(self?"message-row self":"message-row",
                Node("message-bubble-wrap",Node("message-content-stack",Node("message-content",body))));
            row.Id=id;return row;
        }
        static DotFrame Page(string user="",string answer=null,bool typing=false,bool complete=true){
            var list=Node("message-list mx-auto",Row("u0",true,"私密问题"),Row("a0",false,"历史消息"));
            if(user!="")list.Children.Add(Row(user,true,"输入的内容"));
            if(answer!=null)list.Children.Add(Row("a"+user,false,answer,complete));
            var indicator=Node("typing-indicator");
            if(typing)indicator.Children.Add(Text("typing"));
            list.Children.Add(indicator);
            return DotAccessibility.Extract(Node("root",Node("conversation-viewport",Node("",list)),
                Node("conversation-footer",Text("不读草稿"))));
        }
        static DotFrame Bubbles(params string[] replies){
            var list=Node("message-list",Row("u0",true,"以前的问题"),Row("a0",false,"历史消息"),Row("u1",true,"用户的提问"));
            for(int i=0;i<replies.Length;i++){
                bool last=i==replies.Length-1;
                var row=Row(i==0?"au1":"next"+i,false,replies[i],last);
                if(!last)row.Classes+=" grouped-next";
                if(i>0)row.Classes+=" grouped-previous";
                list.Children.Add(row);
            }
            list.Children.Add(Node("typing-indicator"));
            return DotAccessibility.Extract(Node("conversation-viewport",list));
        }
        static void Parts(){
            var m=new DotMonitor();
            m.Update(Page(),0);
            var start=m.Update(Page("u1",null,true),100);
            var a=Bubbles("第一条。","第二条。","第二条。");
            Check(m.Update(a,300)==null,"settling");
            var first=m.Update(a,750);
            Check(first.type=="Stop" && first.text=="第一条。\n第二条。\n第二条。" && first.turn==start.turn && !m.Generating,"grouped rows including deliberate repeats");
            var idle=Bubbles("第一条。","第二条。","第二条。");
            idle.ReadAnswer=delegate{throw new Exception("idle read");};
            Check(m.Update(idle,7300)==null,"idle no reads");
            var b=Bubbles("第一条。","第二条。","第二条。","第四条。","第五条。");
            b.Typing=true;
            Check(m.Update(b,7400)==null && m.Generating,"typing again");
            b.Typing=false;
            Check(m.Update(b,8200)==null,"new bubbles");
            Check(m.Update(null,8450)==null && m.Update(b,8900)==null,"interrupted snapshot");
            var later=m.Update(b,9360);
            Check(later.type=="Continue" && later.turn==start.turn && later.text=="第四条。\n第五条。","only unseen rows");
            Check(m.Update(b,10000)==null && m.Update(a,10400)==null && m.Update(b,11000)==null,"no replay after older frame");
            var c=Bubbles("第一条。","第二条。","第二条。","第四条。","第五条。\n第六条。");
            Check(m.Update(c,11300)==null && m.Update(c,11750).text=="第六条。","added paragraph in same bubble");
            Check(m.Update(c,13000)==null,"same paragraph once");
            var d=Bubbles("第一条。","第二条。","第二条。","第四条。","第五条。\n第六条。","第七条。");
            Check(m.Update(d,61000)==null && m.Update(d,61500).text=="第七条。","late delivery");
            var row=Row("a",false,"前半段。");
            row.First("message-body").Children.Add(Node("message-bubble",Node("markdown-prose-text",Text("后半段。"))));
            var f=DotAccessibility.Extract(Node("conversation-viewport",Node("message-list",Row("u",true,"问题"),row,Node("typing-indicator"))));
            Check(f.ReadAnswer(0)==null && f.ReadAnswer(1)=="前半段。\n后半段。","two bubbles one row");
            Check(String.IsNullOrEmpty(Reply.Expansion("密码是","密码是123456")),"no secret in suffix");
            Check(Reply.Sentences("这是一段很长的话。",3)[0].Length<=3,"remaining budget");
            Console.WriteLine("PASS Dot grouped, repeated, delayed, multi-paragraph and appended messages, no reread and safe suffix");
        }
        static void State(){
            string key=new string('a',64)+"~"+new string('9',32);
            Check(CodexRoute.DotKey("/dots/"+key+"?mode=chat")=="dot:"+key,"dot route");
            foreach(var path in new[]{"","/local/"+key,"/remote/"+key,"/dots/x","/dots/"+key+"/settings","/dots/"+key+"x"})
                Check(CodexRoute.DotKey(path)==null,"bad path");
            var m=new DotMonitor();
            var history=Page();
            history.ReadAnswer=delegate{throw new Exception("read old answer");};
            Check(m.Update(history,0)==null && m.Update(history,900)==null,"history");
            var start=m.Update(Page("u1",null,true),1000);
            Check(start.type=="UserPromptSubmit" && start.source=="dot","user submitted");
            Check(m.Update(Page("u1","流式片段",true),1200)==null,"typing");
            Check(m.Update(Page("u1","没有操作栏",false,false),2000)==null,"no actions");
            Check(m.Update(Page("u1","部分回答"),2200)==null,"partial");
            Check(m.Update(Page("u1","今天辛苦了。"),2800)==null,"updated");
            var final=m.Update(Page("u1","今天辛苦了。"),3300);
            Check(final.type=="Stop" && final.turn==start.turn && final.text=="今天辛苦了。","complete answer only");
            Check(m.Update(Page("u1","今天辛苦了。"),4900)==null,"no repeat");
            var old=Page();Check(m.Update(old,5600)==null,"scroll back");
            Check(m.Update(Page("u1","今天辛苦了。"),6400)==null,"scroll forward");
            var fresh=new DotMonitor();
            fresh.Update(Page("u1","今天辛苦了。"),0);
            Check(fresh.Update(Page("u1","今天辛苦了。"),750)==null,"re-entry");
            Check(new DotMonitor().Update(Page("u1",null,true),180).type=="UserPromptSubmit","new chat in progress");
            var fast=new DotMonitor();fast.Update(Page(),0);
            Check(fast.Update(Page("fast","很快。"),600).type=="UserPromptSubmit","combined frame");
            Check(fast.Update(Page("fast","很快。"),900)==null,"wait");
            Check(fast.Update(Page("fast","很快。"),1500).text=="很快。","fast response");
            Console.WriteLine("PASS Dot routes, app structure, history, inputs, partial, stable, duplicate, scroll, cross-chat and fast answer");
        }
        static volatile string choice;
        static volatile DotFrame current;
        static Actor actor;
        static void Until(Func<bool> check,string label){
            var watch=Stopwatch.StartNew();
            do{
                actor.Step(true);
                using(var f=actor.Render.Frame()){}
                if(check())return;
                Thread.Sleep(18);
            }while(watch.ElapsedMilliseconds<11000);
            throw new Exception(label+" "+actor.Mode+" "+actor.Input.Local.DotState+" "+actor.Owner);
        }
        static void Send(string type,string turn,string text){
            actor.Input.Events.Enqueue(new MessageEvent{type=type,turn=turn,source="dot",text=text});
        }
        static void QueueCases(){
            using(actor=new Actor(true,null,new Speech(true,Path.GetFullPath(@"tests\MockVoice.ps1"),
                    Path.GetFullPath(@"tests\MockStandard.ps1")))){
                Send("Stop","one","第一条。");Send("Continue","one","第二条。");
                Until(()=>actor.Owner=="none" && actor.Voice.Played==2,"two deliveries in one tick");
                Send("Stop","empty","密码是123456");
                Send("Continue","empty","正常正文。");
                Until(()=>actor.Owner=="none" && actor.Voice.Played==3,"body after filtered bubble");
                actor.Muted=true;actor.Step(false);actor.Muted=false;
                Send("Continue","empty","静音后不补读。");actor.Step(false);
                Check(actor.Owner=="none" && !actor.Voice.Busy,"no revival after mute");
                Send("Stop","manual","稍后停止。");actor.Step(false);
                actor.Cancel();Send("Continue","manual","停止后不补读。");actor.Step(false);
                Check(actor.Owner=="none" && !actor.Voice.Busy,"manual cancel");
                Send("Stop","long",new string('长',Reply.Limit));actor.Step(false);
                Check(actor.Owner=="dot","long answer started");
                actor.SetGameMode(true);actor.SetGameMode(false);
                Send("Continue","long","暂停后不补读。");actor.Step(false);
                Check(actor.Owner=="none" && !actor.Voice.Busy,"no revival after game");
                Console.WriteLine("PASS same-tick queue, filtered opening, mute, cancel, game pause");
            }
        }
        static void SpeechFlow(){
            choice=null;
            using(actor=new Actor(true,null,new Speech(true,Path.GetFullPath(@"tests\MockVoice.ps1"),
                       Path.GetFullPath(@"tests\MockStandard.ps1")),()=>choice)){
                var l=actor.Input.Local;
                l.ReadDot=()=>current;
                current=Page();choice="dot:demo";
                Until(()=>l.DotState=="tracking" && actor.Render.Status=="ready","bind");
                Check(l.Count==0 && actor.Voice.Played==0,"skip history");
                Check(!l.Accept(new MessageEvent{session=choice}),"no hook crossover");
                current=Page("u1",null,true);
                Until(()=>actor.Mode=="thinking" && l.DotState=="generating","thinking");
                current=Page("u1","测试回复。");
                Until(()=>actor.Owner=="dot" && actor.Mode=="speaking" && actor.MouthFrames>0,"dot voice and mouth");
                int worker=actor.Voice.WorkerId;
                Check(l.DotCount==1 && worker>0,"one dot answer");
                current=Bubbles("测试回复。","后续消息。");
                Until(()=>actor.Voice.Played==2 && actor.Mode=="speaking","follow-up plays");
                Until(()=>actor.Owner=="none" && !actor.Voice.Busy,"natural end");
                Check(l.DotCount==1 && l.DotContinuations==1 && actor.Voice.WorkerId==worker,"same turn");
                long lips=actor.MouthFrames;
                current=Bubbles("测试回复。","后续消息。","停顿后再继续。");
                Until(()=>actor.Owner=="dot" && actor.Voice.Played==3 && actor.MouthFrames>lips,"resume after silence with animation");
                actor.Input.Events.Enqueue(new MessageEvent{type="Stop",turn="h",source="harness",text="测试朗读。"});
                Until(()=>actor.Owner=="harness" && actor.Mode=="speaking","Harness preempts");
                Check(worker==actor.Voice.WorkerId,"same voice");
                current=Bubbles("测试回复。","后续消息。","停顿后再继续。","旧回复不能抢回。");
                Until(()=>l.DotContinuations==3 && actor.Owner=="none" && actor.Input.Events.IsEmpty,"Harness finishes");
                Check(actor.Voice.Played==4,"stale continuation ignored");
                actor.Input.Events.Enqueue(new MessageEvent{type="Stop",turn="h-again",source="harness",text="继续测试。"});
                Until(()=>actor.Owner=="harness" && actor.Mode=="speaking","Harness active before switch");
                choice="dot:other";
                Until(()=>l.Selected==choice && l.DotState=="tracking","room switch");
                Check(actor.Owner=="harness" && l.DotCount==1,"keep Harness voice");
                actor.Input.Events.Enqueue(new MessageEvent{type="Stop",turn="h2",source="harness",text="测试朗读。"});
                Until(()=>actor.Owner=="harness" && actor.Mode=="speaking","second Harness");
                current=Page("u2",null,true);
                Until(()=>l.DotState=="generating","second question");
                current=Page("u2","第二句。");
                Until(()=>actor.Owner=="dot" && actor.Mode=="speaking","next reply");
                Check(worker==actor.Voice.WorkerId && l.DotCount==2,"same worker");
                l.DotEnabled=false;
                Until(()=>actor.Owner=="none" && l.DotState=="off","off");
                current=Page("u3","不要读旧内容。");l.DotEnabled=true;
                Until(()=>l.DotState=="tracking","on");
                Check(l.DotCount==2,"no stale reply");
                current=Page("u4",null,true);
                Until(()=>actor.Mode=="thinking","pending");
                choice=null;
                Until(()=>l.Selected==null && actor.Mode=="idle","back to another route");
                Check(l.DotCount==2,"no old answer on switch");
                Console.WriteLine("PASS silent Dot / Harness, mouth, reuse worker, switch, disable and no history replay");
            }
        }
        static void Main(){State();Parts();SpeechFlow();QueueCases();}
    }
}
