using System;
using System.Diagnostics;
using System.IO;
using System.Threading;
using System.Web.Script.Serialization;

namespace GanyuChat {
    // Every path and event in this fixture belongs to the temporary test home.
    class FollowTest {
        static string home, first, second;
        static volatile string choice;
        static Actor a;
        static SessionEvents local;
        static void Check(bool ok,string label){if(!ok)throw new Exception(label);}
        static string FileFor(string id){return Path.Combine(home,"sessions","rollout-2026-12-26T10-00-00-"+id+".jsonl");}
        static void Append(string id,string turn,string kind="task_complete",bool nested=false){
            var e=new {timestamp="2026-12-26T10:00:00.000Z",type="event_msg",payload=new {
                type=kind,turn_id=turn,root_turn_id=nested?"root":turn,last_agent_message="测试朗读。"}};
            File.AppendAllText(FileFor(id),new JavaScriptSerializer().Serialize(e)+"\n");
        }
        static void Until(Func<bool> done,string label,bool step=true){
            var timer=Stopwatch.StartNew();
            do{
                if(step)a.Step(false);
                if(done())return;
                Thread.Sleep(15);
            }while(timer.ElapsedMilliseconds<6500);
            throw new Exception(label+" / "+local.Status+" / "+a.Mode+" / "+a.Owner);
        }
        static void Switch(string id){
            int v=local.Version;
            choice=id;
            Until(()=>local.Version>v && local.Selected==id && local.Status==(id==null?"waiting":"ready"),"changed thread");
            a.Step(false);
        }
        public static int Main(string[] args){
            try{
                home=args[0];first=args[1];second=args[2];
                Guid parsed;
                if(!File.Exists(Path.Combine(home,"fixture"))||!Guid.TryParse(first,out parsed)||!Guid.TryParse(second,out parsed))return 2;
                var route=new CodexRoute(home);
                var expected=args[3]=="none"?null:FileFor(args[3]);
                Check(route.SelectedFile()==expected,"route resolution");
                if(args.Length==4)return 0;
                Append(first,"past");Append(second,"past");
                choice=first;
                Directory.SetCurrentDirectory(AppDomain.CurrentDomain.BaseDirectory);
                using(a=new Actor(true,null,new Speech(true,Path.GetFullPath(@"tests\MockVoice.ps1"),
                    Path.GetFullPath(@"tests\MockStandard.ps1")),()=>choice==null?null:FileFor(choice))){
                    local=a.Input.Local;
                    Until(()=>local.Status=="ready","initial bind");
                    Check(local.Selected==first && local.Count==0,"no history");
                    Append(second,"hidden");Append(first,"child","task_complete",true);
                    Append(first,"q","task_started");
                    Until(()=>a.Mode=="thinking","prompt");
                    Check(local.Count==1 && a.Voice.Played==0,"no children or inactive threads");
                    Append(first,"q");
                    Until(()=>a.Owner=="codex"&&a.Mode=="speaking","first voice");
                    Switch(second);
                    Check(a.Owner=="none"&&!a.Voice.Busy,"cancel old speech");
                    Check(!local.Accept(new MessageEvent{session=first}),"inactive hook ignored");
                    Check(!local.Accept(new MessageEvent()),"unscoped hook ignored");
                    var hook=new MessageEvent{session=second,type="Stop",turn="q",source="hook",text="测试朗读。"};
                    Check(local.Accept(hook),"current hook");
                    a.Input.Events.Enqueue(hook);
                    Append(second,"q");
                    Until(()=>a.Voice.Played==2&&local.Count==3,"same turn id on second thread");
                    Until(()=>a.Owner=="none","no duplicate voice");
                    Check(a.Voice.Played==2,"deduplicated hook and event");
                    Append(second,"queued");
                    Until(()=>local.Count==4,"queued",false);
                    choice=first;
                    Until(()=>local.Selected==first && local.Status=="ready","move while queued",false);
                    a.Step(false);
                    Check(a.Owner=="none" && a.Voice.Played==2,"drop stale queue");
                    a.Input.Events.Enqueue(new MessageEvent{type="Stop",turn="h",source="harness",text="测试朗读。"});
                    Until(()=>a.Owner=="harness"&&a.Mode=="speaking","harness voice");
                    Switch(second);
                    Check(a.Owner=="harness"&&a.Voice.Busy,"keep Harness speaking");
                    Switch(null);
                    Check(!local.Accept(hook),"no local selection");
                    Append(first,"inactive");
                    Switch(first);
                    Check(a.Voice.Played==3,"no replay on return");
                    Append(first,"back");
                    Until(()=>a.Owner=="codex"&&a.Voice.Played==4,"follow on return");
                    a.Muted=true;
                    Switch(second);
                    Append(second,"muted");
                    Until(()=>a.Result=="muted","muted after switch");
                    Check(a.Voice.Played==4 && !a.Voice.Busy,"mute preserved");
                    Console.WriteLine("PASS switching, queue isolation, no history, new reply, no duplicate, child filtering, mute and independent Harness");
                }
                return 0;
            }catch(Exception ex){Console.Error.WriteLine(ex.Message);return 1;}
        }
    }
}
