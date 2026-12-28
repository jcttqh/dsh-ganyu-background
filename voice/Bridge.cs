using System;
using System.Collections.Concurrent;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Pipes;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

namespace GanyuChat {
    internal sealed class MessageEvent {
        static long sequence;
        internal readonly long Arrival=Interlocked.Increment(ref sequence);
        public string type{get;set;}
        public string turn{get;set;}
        public string text{get;set;}
        public string source{get;set;}
        public string session{get;set;}
        internal int Version;
    }
    internal sealed class Bridge : IDisposable {
        public static readonly string Name="GanyuChat-"+(SessionEvents.Follow?"desktop-v1":SessionEvents.ThreadId);
        public readonly ConcurrentQueue<MessageEvent> Events=new ConcurrentQueue<MessageEvent>();
        public volatile string Status="starting";
        public readonly SessionEvents Local;
        public int Count;
        readonly string address;
        volatile bool closed;
        NamedPipeServerStream server;
        public Bridge(bool test,string testSession=null,Func<string> selection=null) {
            address=Name+(test?"-test":"");
            if(!test && SessionEvents.Follow)selection=new CodexRoute().SelectedSource;
            if(!test || testSession!=null || selection!=null)
                Local=new SessionEvents(test?testSession:SessionEvents.CurrentPath,Enqueue,selection);
            if(!test && selection==null && SessionEvents.CurrentPath==null){Status="unbound";return;}
            new Thread(Listen){IsBackground=true}.Start();
        }
        void Enqueue(MessageEvent data){
            if(data==null || closed || Events.Count>=16)return;
            Events.Enqueue(data);
            Interlocked.Increment(ref Count);
        }
        void Listen() {
            var security=new PipeSecurity();
            security.SetAccessRuleProtection(true,false);
            security.AddAccessRule(new PipeAccessRule(WindowsIdentity.GetCurrent().User,PipeAccessRights.FullControl,AccessControlType.Allow));
            var json=new JavaScriptSerializer();
            byte[] buffer=new byte[202500];
            while(!closed) {
                try {
                    using(var pipe=new NamedPipeServerStream(address,PipeDirection.InOut,1,PipeTransmissionMode.Byte,PipeOptions.Asynchronous,8192,1024,security)) {
                        server=pipe;
                        if(closed) break;
                        Status="ready";
                        pipe.WaitForConnection();
                        int used=0;
                        while(used<buffer.Length){
                            var read=pipe.BeginRead(buffer,used,buffer.Length-used,null,null);
                            // .NET Framework EndRead waits on and owns this event.
                            if(!read.AsyncWaitHandle.WaitOne(1300))break;
                            int n=pipe.EndRead(read);
                            if(n<=0) break;
                            used+=n;
                            if(buffer[used-1]!=10)continue;
                            var data=json.Deserialize<MessageEvent>(Encoding.UTF8.GetString(buffer,0,used));
                            if(data!=null && (data.type=="Stop"||data.type=="UserPromptSubmit"||data.type=="Interrupt") && Events.Count<16){
                                data.source="hook";
                                if(Local==null || Local.Accept(data))Enqueue(data);
                            }
                            break;
                        }
                    }
                } catch(Exception ex) {
                    if(!closed){
                        if(address.EndsWith("-test")) Console.Error.WriteLine(ex.GetType().Name+" "+ex.TargetSite.Name);
                        Status="retry";Thread.Sleep(220);
                    }
                }
            }
        }
        public void Dispose() {closed=true;if(Local!=null)Local.Dispose();try{if(server!=null)server.Dispose();}catch{}}
    }
    internal sealed class Renderer : IDisposable {
        public volatile string Status="starting";
        public volatile string Reason="none";
        readonly AutoResetEvent request=new AutoResetEvent(false);
        readonly Thread thread;
        volatile bool closed;
        volatile bool requested;
        volatile string command;
        Bitmap next;
        Process worker;
        public Renderer(){
            thread=new Thread(Run){IsBackground=true};
            thread.Start();
        }
        public bool Ask(string json){
            if(requested || Status!="ready")return false;
            requested=true;
            command=json;
            request.Set();
            return true;
        }
        public Bitmap Frame(){return Interlocked.Exchange(ref next,null);}
        string Line(Process child,int timeout){
            var task=child.StandardOutput.ReadLineAsync();
            if(!task.Wait(timeout)) throw new TimeoutException();
            return task.Result;
        }
        void Run(){
            while(!closed) {
                try {
                    Status="loading";
                    string path=Path.Combine(AppDomain.CurrentDomain.BaseDirectory,@"ganyu-src\viewer\companion-worker.mjs");
                    string node=Environment.GetEnvironmentVariable("GANYU_NODE") ??
                        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),@"nodejs\node.exe");
                    var info=new ProcessStartInfo(node,"\""+path+"\"") {
                        CreateNoWindow=true,UseShellExecute=false,RedirectStandardOutput=true,RedirectStandardInput=true,RedirectStandardError=true,
                        StandardOutputEncoding=Encoding.ASCII,WorkingDirectory=Path.GetDirectoryName(path)
                    };
                    using(var child=Process.Start(info)){
                        worker=child;
                        Reason="starting";
                        child.ErrorDataReceived+=delegate(object sender,DataReceivedEventArgs e){
                            if(e.Data!=null && e.Data.StartsWith("Ganyu worker stopped (")) Reason=e.Data;
                        };
                        child.BeginErrorReadLine();
                        try {
                            if(Line(child,35000)!="READY") throw new IOException();
                            Reason="none";
                            Status="ready";
                            requested=false;
                            while(!closed){
                                if(!request.WaitOne(500)){if(child.HasExited)break;continue;}
                                if(closed) break;
                                byte[] line=Encoding.ASCII.GetBytes(command+"\n");
                                child.StandardInput.BaseStream.Write(line,0,line.Length);
                                child.StandardInput.BaseStream.Flush();
                                var result=Line(child,5000);
                                if(String.IsNullOrEmpty(result))throw new IOException();
                                using(var mem=new MemoryStream(Convert.FromBase64String(result)))
                                using(var png=new Bitmap(mem)){
                                    Bitmap old=Interlocked.Exchange(ref next,new Bitmap(png));
                                    if(old!=null)old.Dispose();
                                }
                                requested=false;
                            }
                        } finally {
                            try {child.StandardInput.Close();if(!child.WaitForExit(1400))child.Kill();} catch {}
                        }
                    }
                } catch(Exception e) {
                    Reason=Reason+" "+e.GetType().Name+" "+e.TargetSite.Name;
                }
                if(!closed){
                    Status="retry";
                    request.WaitOne(5500);
                }
            }
        }
        public void Dispose(){
            closed=true;request.Set();
            if(!thread.Join(1800))try{worker.Kill();}catch{}
            Bitmap left=Frame();if(left!=null)left.Dispose();
        }
    }
}
