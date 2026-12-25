using System;
using System.Collections.Concurrent;
using System.IO;
using System.IO.Pipes;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

namespace GanyuChat {
    // One duplex connection per local DSH host. Frames never carry text or session IDs.
    internal sealed class HarnessLink : IDisposable {
        public const string Name="GanyuVoice-Harness-v1";
        sealed class Request {
            public string type {get; set;}
            public bool active {get; set;}
            public string turn {get; set;}
            public string text {get; set;}
        }
        sealed class Entry { public int version; public MessageEvent message; }
        volatile ConcurrentQueue<Entry> inbox=new ConcurrentQueue<Entry>();
        readonly string address;
        volatile bool closed;
        volatile NamedPipeServerStream server;
        volatile int version; // odd while bound to a main chat, independent of OS focus
        int sending;
        public volatile bool Connected;
        public int Count,Frames,Connects,FocusChanges;
        public int Focus { get { int v=version; return Connected && (v&1)!=0?v:0; } }
        public HarnessLink(string address=Name) {
            this.address=address;
            new Thread(Listen){IsBackground=true,Name="Ganyu Harness link"}.Start();
        }
        void SetFocus(bool active) {
            inbox=new ConcurrentQueue<Entry>();
            version=(version&~1)+2+(active?1:0);
            if(active)Interlocked.Increment(ref FocusChanges);
        }
        void Receive(Request r){
            if(r==null)return;
            if(r.type=="Focus"){ SetFocus(r.active); return; }
            int v=Focus;
            if(v==0 || (r.type!="UserPromptSubmit" && r.type!="Stop" && r.type!="Interrupt")
                || String.IsNullOrWhiteSpace(r.turn) || r.turn.Length>128 || inbox.Count>=48)return;
            if(r.type=="Stop" && (String.IsNullOrWhiteSpace(r.text) || r.text.Length>32768))return;
            inbox.Enqueue(new Entry{version=v,message=new MessageEvent{source="harness",type=r.type,
                turn="dsh/"+r.turn,text=r.type=="Stop"?r.text:""}});
            Interlocked.Increment(ref Count);
        }
        public bool Take(int focus,out MessageEvent message){
            Entry entry;
            var queue=inbox;
            if(focus!=0 && Focus==focus && queue.TryDequeue(out entry) &&
               entry.version==focus && Focus==focus){
                message=entry.message; return true;
            }
            message=null;
            return false;
        }
        void Listen(){
            var security=new PipeSecurity();
            security.SetAccessRuleProtection(true,false);
            security.AddAccessRule(new PipeAccessRule(WindowsIdentity.GetCurrent().User,PipeAccessRights.FullControl,AccessControlType.Allow));
            var json=new JavaScriptSerializer(){MaxJsonLength=202500,RecursionLimit=8};
            var utf8=new UTF8Encoding(false,true);
            var chunk=new byte[8192]; var line=new byte[202500];
            while(!closed){
                try {
                    using(var p=new NamedPipeServerStream(address, PipeDirection.InOut,1,PipeTransmissionMode.Byte,
                            PipeOptions.Asynchronous,8192,2048,security)){
                        server=p;
                        if(closed)break;
                        p.WaitForConnection();
                        Interlocked.Increment(ref Connects);
                        Connected=true;
                        int used=0,n;
                        while(!closed && (n=p.Read(chunk,0,chunk.Length))>0) {
                            for(int i=0;i<n;i++){
                                if(chunk[i]==10){
                                    if(used>0)Receive(json.Deserialize<Request>(utf8.GetString(line,0,used)));
                                    used=0;
                                } else if(used<line.Length)line[used++]=chunk[i];
                                else throw new InvalidDataException();
                            }
                        }
                    }
                }catch(Exception){if(!closed)Thread.Sleep(65);}
                finally{Connected=false;SetFocus(false);server=null;}
            }
        }
        // Keep at most one frame in flight. A paused UI cannot accumulate old lip poses.
        public bool Send(int focus,string json){
            var p=server;
            if(focus==0 || focus!=Focus || p==null || Interlocked.CompareExchange(ref sending,1,0)!=0)return false;
            try {
                byte[] b=Encoding.UTF8.GetBytes(json+"\n");
                p.BeginWrite(b,0,b.Length,ar=>{
                    try {p.EndWrite(ar);Interlocked.Increment(ref Frames);}
                    catch {try{p.Dispose();}catch{}}
                    finally {Interlocked.Exchange(ref sending,0);}
                },null);
                return true;
            } catch{Interlocked.Exchange(ref sending,0);return false;}
        }
        public void Dispose(){closed=true;var p=server;try{if(p!=null)p.Dispose();}catch{}}
    }
}
