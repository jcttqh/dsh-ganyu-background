using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace GanyuChat {
    internal sealed class Desktop : ApplicationContext {
        readonly Actor actor;
        readonly HarnessLink harness=new HarnessLink();
        readonly Layer layer=new Layer();
        readonly VoiceMeter meter=new VoiceMeter();
        readonly VoicePanel panel=new VoicePanel();
        readonly GameWatch games=new GameWatch();
        VoiceMeter.Snapshot reading;
        int voicePid, playedAtStart;
        readonly System.Windows.Forms.Timer timer=new System.Windows.Forms.Timer();
        readonly NotifyIcon tray=new NotifyIcon();
        readonly ContextMenuStrip menu=new ContextMenuStrip();
        readonly Stopwatch clock=Stopwatch.StartNew();
        readonly JavaScriptSerializer json=new JavaScriptSerializer();
        readonly ToolStripMenuItem state=new ToolStripMenuItem("正在加载甘雨…");
        ToolStripMenuItem mute, hide, high,fit,quality,hq,voiceInfo,showStats,autoGame,dot;
        Icon icon;
        Bitmap frame;
        bool hidden,changed,disposed;
        long lastReport,previewUntil;
        string lastKey="";
        Rectangle old;
        const string enabled="enabled.flag";
        public Desktop(bool resume=false) {
            actor=new Actor(false,greetOnReady:!resume);
            state.Enabled=false;
            menu.Items.Add(state);
            menu.Items.Add(new ToolStripSeparator());
            Item("试说一句",delegate { if(actor.Voice.GameMode)return;hidden=false;hide.Checked=false;previewUntil=clock.ElapsedMilliseconds+10000; });
            Item("停止这次朗读",delegate {previewUntil=0;actor.Cancel();});
            quality=new ToolStripMenuItem("音质");
            hq=new ToolStripMenuItem("仅高音质");
            voiceInfo=new ToolStripMenuItem("正在加载语音…"){Enabled=false};
            autoGame=new ToolStripMenuItem("游戏时暂停语音并释放显存"){Checked=true};
            autoGame.Click+=delegate {
                autoGame.Checked=!autoGame.Checked;
                UpdateGameMode(clock.ElapsedMilliseconds);
                RefreshQuality();
                Save();
            };
            quality.DropDownItems.AddRange(new ToolStripItem[]{hq,new ToolStripSeparator(),autoGame,voiceInfo});
            hq.Click+=delegate {actor.SelectQuality("hq");RefreshQuality();};
            menu.Items.Add(quality);
            dot=Item("朗读 Dot 普通聊天",delegate {
                dot.Checked=!dot.Checked;
                actor.Input.Local.DotEnabled=dot.Checked;
                if(!dot.Checked && actor.Owner=="dot")actor.Cancel();
                Save();
            });
            dot.Checked=true;
            mute=Item("静音",delegate {
                mute.Checked=actor.Muted=!actor.Muted;
                if(actor.Muted)actor.Cancel();
                else if(!hidden)actor.Voice.Prepare();
                Save();
            });
            hide=Item("隐藏甘雨",delegate {
                hide.Checked=hidden=!hidden;if(hidden){actor.Cancel();previewUntil=0;}
                else if(!actor.Muted)actor.Voice.Prepare();
            });
            showStats=Item("头顶显示语音开销",delegate {showStats.Checked=!showStats.Checked;Save();});
            showStats.Checked=true;
            high=Item("移至右上方",delegate { high.Checked=layer.High=!layer.High;Save(); });
            fit=Item("窄窗口自动缩小和淡化",delegate { fit.Checked=layer.AutoFit=!layer.AutoFit;Save(); });
            Load();
            actor.Input.Local.DotEnabled=dot.Checked;
            UpdateGameMode(clock.ElapsedMilliseconds);
            if(!actor.Muted)actor.Voice.Prepare();
            RefreshQuality();
            fit.Checked=layer.AutoFit;
            Choices("大小",new[]{145,195,245,315},layer.DesiredWidth,false);
            Choices("不透明度",new[]{38,55,76,90},layer.OpacityPct,true);
            menu.Items.Add(new ToolStripSeparator());
            Item("退出并停用",delegate {
                try{File.Delete(enabled);}catch{}
                ExitThread();
            });
            tray.Icon=SystemIcons.Application;
            tray.Text="甘雨 · Codex";
            tray.ContextMenuStrip=menu;
            tray.DoubleClick+=delegate {previewUntil=0;actor.Cancel();};
            tray.Visible=true;
            try{File.WriteAllText(enabled,"on");}catch{}
            timer.Interval=25;
            timer.Tick+=delegate {Tick();};
            timer.Start();
        }
        ToolStripMenuItem Item(string caption,Action action) {
            var item=new ToolStripMenuItem(caption);
            item.Click+=delegate {action();};
            menu.Items.Add(item);
            return item;
        }
        void UpdateGameMode(long now){
            games.Poll(now,autoGame.Checked);
            if(games.Active==actor.Voice.GameMode)return;
            previewUntil=0;
            actor.Disabled=hidden;
            actor.SetGameMode(games.Active);
        }
        void RefreshQuality(){
            var v=actor.Voice;
            hq.Enabled=v.State=="error";
            hq.Checked=!hq.Enabled;
            hq.Text=hq.Enabled?"重试高音质":"仅高音质";
            quality.Text=v.GameMode?"音质 · 游戏暂停中":"音质 · 高音质";
            voiceInfo.Text=v.State=="error"?"高音质不可用，已停止朗读":
                v.GameMode?(games.CoolingDown?"等待恢复高音质":"语音进程已关闭"):
                v.State=="starting"?"正在预热高音质模型…":
                v.State=="draining"?"正在丢弃上次合成结果":
                v.State=="loading"?"正在合成语音…":
                v.State=="playing"?"正在朗读":
                v.State=="standby"?"语音进程已启动":"语音未启动";
        }
        void Choices(string title,int[] choices,int initial,bool opacity) {
            var group=new ToolStripMenuItem(title);
            foreach(int value in choices){
                var item=new ToolStripMenuItem(value+(opacity?"%":" 像素"));
                item.Checked=value==initial;
                item.Click+=delegate {
                    foreach(ToolStripMenuItem other in group.DropDownItems)other.Checked=other==item;
                    if(opacity) layer.OpacityPct=value; else layer.DesiredWidth=value;
                    fit.Checked=layer.AutoFit=false;
                    Save();
                };
                group.DropDownItems.Add(item);
            }
            menu.Items.Add(group);
        }
        void Load(){
            try{
                var p=File.ReadAllLines("settings.txt");
                int d=int.Parse(p[0]),a=int.Parse(p[1]);
                if(d>=135 && d<=330 && a>=25 && a<=95){
                    layer.DesiredWidth=d;layer.OpacityPct=a;
                    layer.High=high.Checked=p[2]=="1";actor.Muted=mute.Checked=p[3]=="1";
                    if(p.Length>4)layer.AutoFit=p[4]=="1";
                    if(p.Length>6)showStats.Checked=p[6]!="0";
                    if(p.Length>7)autoGame.Checked=p[7]!="0";
                    if(p.Length>8)dot.Checked=p[8]!="0";
                }
            }catch{}
        }
        void Save(){
            changed=true;
            try{ File.WriteAllLines("settings.txt",new[]{Convert.ToString(layer.DesiredWidth),Convert.ToString(layer.OpacityPct),layer.High?"1":"0",actor.Muted?"1":"0",layer.AutoFit?"1":"0",actor.Voice.Selected,showStats.Checked?"1":"0",autoGame.Checked?"1":"0",dot.Checked?"1":"0"}); }catch{}
        }
        object UpdateStats(bool foreground,bool inHarness) {
            var v=actor.Voice;
            int worker=v.WorkerId;
            if(voicePid!=worker){voicePid=worker;playedAtStart=v.Played;}
            bool active=(foreground||inHarness) && showStats.Checked;
            meter.Track(active?worker:0);
            if(!active || !foreground){
                if(layer.Panel!=null){layer.Panel=null;panel.Dispose();changed=true;}
                reading=null;
                if(!active)return null;
            }
            reading=meter.Latest;
            string state=actor.Muted || (inHarness && v.GameMode)?"muted":v.State;
            int ms=worker>0 && v.Played>playedAtStart?v.FirstAudioMs:0;
            if(inHarness)return new {enabled=true,state=state,firstMs=ms,
                ramBytes=reading==null?null:reading.Ram,vramBytes=reading==null?null:reading.Vram,
                cpuPercent=reading==null?null:reading.Cpu,gpuPercent=reading==null?null:reading.Gpu};
            var placement=layer.Placement;
            if(panel.Update(placement.Width,layer.DpiScale,reading,state,ms)){
                layer.Panel=panel.Image;
                changed=true;
            }
            return null;
        }
        void Tick(){
            long now=clock.ElapsedMilliseconds;
            UpdateGameMode(now);
            bool foreground=!hidden && layer.Locate();
            bool inHarness=!hidden && layer.HarnessForeground && harness.Focus!=0;
            if(!foreground) layer.Conceal();
            if(previewUntil!=0 && now>previewUntil)previewUntil=0;
            bool preview=previewUntil>0 && (foreground||inHarness) && !menu.Visible;
            if(preview)previewUntil=0;
            actor.Disabled=hidden;
            actor.Route(foreground,inHarness,harness,UpdateStats(foreground,inHarness),preview);
            Bitmap received=actor.Render.Frame();
            if(received!=null){
                actor.Frames++;
                if(frame!=null) frame.Dispose();
                frame=received;
                if(icon==null){
                    icon=layer.MakeIcon(frame);
                    tray.Icon=icon;
                }
            }
            if(foreground && frame!=null && (received!=null||changed||old!=layer.Placement||!layer.ShownNow)){
                layer.PaintFrame(frame);
                old=layer.Placement;changed=false;
            }
            if(foreground && frame!=null)layer.Maintain(now);
            string key=actor.Mode+"-"+actor.Render.Status+"-"+actor.Voice.Status+"-"+layer.ShownNow+"-"+actor.Input.Count+"-"+layer.ClickThrough+"-"+actor.Input.Local.Status+"-"+actor.Result+"-"+layer.AboveHost+"-"+layer.Pinned;
            var v=actor.Voice;
            key+="-"+v.Selected+"-"+v.Actual+"-"+v.State+"-"+v.Reason+"-"+v.Fallback+"-"+actor.Muted+"-"+hidden;
            key+="-"+showStats.Checked+"-"+layer.PanelHit;
            key+="-"+autoGame.Checked+"-"+v.GameMode+"-"+games.Active+"-"+games.CoolingDown;
            key+="-"+actor.Owner+"-"+harness.Connected+"-"+harness.Focus+"-"+harness.Count+"-"+harness.Connects+"-"+actor.Input.Local.Version;
            string dotState=actor.Input.Local.DotState;
            key+="-"+dot.Checked+"-"+dotState+"-"+actor.Input.Local.DotCount+"-"+actor.Input.Local.DotContinuations;
            key+="-"+actor.Input.Local.DotStage+"-"+actor.DotResult+"-"+actor.DotFinished;
            if(key!=lastKey || now-lastReport>(actor.Mode=="speaking"?500:reading!=null?1000:10000)){
                RefreshQuality();
                string message=actor.Render.Status=="retry"?"渲染重试中":actor.Render.Status!="ready"?"加载中":
                    hidden?"已隐藏":actor.Muted?"已静音":v.State=="error"?"语音不可用":actor.Mode=="speaking"?"朗读中":
                    v.State=="starting"?"高音质预热中":
                    actor.Waiting||actor.Voice.Status=="loading"?"语音合成中":
                    dotState=="generating" && actor.Owner=="none"?"Dot 正在回复":actor.Mode=="thinking"?"思考中":
                    inHarness?"已连接 DeepSeek Harness":dotState=="tracking"?"已连接 Dot 普通聊天":
                    dotState=="unavailable"?"暂时无法读取 Dot 普通聊天":
                    actor.Input.Local.Status=="ready"?"已连接当前对话":"等待对话事件";
                if(actor.Owner=="codex")message+=" · Codex";
                if(actor.Owner=="dot")message+=" · Dot";
                if(actor.Owner=="harness")message+=" · Harness";
                if(v.GameMode)message=games.CoolingDown?"等待恢复高音质":"游戏中 · 语音已暂停";
                tray.Text=state.Text="甘雨 · "+message;
                Report(key,now);
            }
        }
        void Report(string key,long now){
            lastKey=key;lastReport=now;
            try{
                var r=layer.Placement;
                var b=layer.PanelBounds;
                var snapshot=reading;
                var data=new{
                    time=DateTime.Now.ToString("s"),pid=Process.GetCurrentProcess().Id,render=actor.Render.Status,detail=actor.Render.Reason,
                    frames=actor.Frames, target=layer.Target,visible=layer.ShownNow,hit=layer.ClickThrough,winError=layer.Failed,
                    aboveHost=layer.AboveHost,pinned=layer.Pinned,layerRepairs=layer.LayerRepairs,positionError=layer.PositionError,
                    x=r.Left,y=r.Top,width=r.Width,opacity=layer.ActualOpacity,pipe=actor.Input.Status,
                    received=actor.Input.Count,lastEvent=actor.Last,mode=actor.Mode,speech=actor.Voice.Status,played=actor.Voice.Played,
                    voiceSelected=actor.Voice.Selected,voiceActual=actor.Voice.Actual,voiceState=actor.Voice.State,
                    gameAuto=autoGame.Checked,gameMode=actor.Voice.GameMode,gameCoolingDown=games.CoolingDown,
                    voiceOwner=actor.Owner,voicePolicy="latest-reply",harnessConnected=harness.Connected,
                    harnessBound=harness.Focus!=0,harnessFocused=layer.HarnessForeground && harness.Focus!=0,
                    harnessConnects=harness.Connects,harnessFocusChanges=harness.FocusChanges,
                    harnessEvents=harness.Count,harnessFrames=harness.Frames,
                    voiceFallback=actor.Voice.Fallback,voiceReason=actor.Voice.Reason,
                    firstAudioMs=actor.Voice.FirstAudioMs,underruns=actor.Voice.Underruns,
                    voicePanel=new{enabled=showStats.Checked,visible=layer.ShownNow&&layer.Panel!=null,
                        x=b.Left,y=b.Top,width=b.Width,height=b.Height,hit=layer.Panel==null?"off":layer.PanelHit,
                        worker=voicePid,ramBytes=snapshot==null?null:snapshot.Ram,vramBytes=snapshot==null?null:snapshot.Vram,
                        cpuPercent=snapshot==null?null:snapshot.Cpu,gpuPercent=snapshot==null?null:snapshot.Gpu},
                    session=actor.Input.Local.Status,localEvents=actor.Input.Local.Count,source=actor.Origin,result=actor.Result,
                    codexMode=actor.Input.Local.Automatic?"follow":SessionEvents.CurrentPath==null?"unbound":"pinned",
                    codexChanges=actor.Input.Local.Version,
                    dotEnabled=actor.Input.Local.DotEnabled,dotState=actor.Input.Local.DotState,dotEvents=actor.Input.Local.DotCount,
                    dotContinuations=actor.Input.Local.DotContinuations,
                    finished=actor.Voice.Finished,voiced=actor.Voice.Voiced,
                    dotCheck=actor.DotReport(),
                    talkFrames=actor.TalkFrames,mouthFrames=actor.MouthFrames,
                    muted=actor.Muted
                };
                File.WriteAllText("status.json",json.Serialize(data),new UTF8Encoding(false));
            } catch {}
        }
        protected override void Dispose(bool disposing) {
            if(disposing && !disposed){
                disposed=true;
                timer.Stop();timer.Dispose();tray.Visible=false;tray.Dispose();menu.Dispose();
                if(icon!=null)icon.Dispose();
                if(frame!=null)frame.Dispose();
                layer.Conceal();layer.Dispose();
                panel.Dispose();meter.Dispose();
                harness.Dispose();actor.Dispose();
                try{ File.WriteAllText("status.json","{\"running\":false}"); }catch{}
            }
            base.Dispose(disposing);
        }
    }
    internal static class Program {
        [STAThread] static void Main(string[] args) {
            Directory.SetCurrentDirectory(AppDomain.CurrentDomain.BaseDirectory);
            bool single;
            using(var mutex=new Mutex(true,@"Local\"+Bridge.Name,out single)){
                if(!single)return;
                try{
                    Layer.SetupDpi();
                    Application.EnableVisualStyles();
                    Application.SetCompatibleTextRenderingDefault(false);
                    Application.SetUnhandledExceptionMode(UnhandledExceptionMode.ThrowException);
                    using(var shell=new Desktop(Array.IndexOf(args,"--resume")>=0))Application.Run(shell);
                }catch(Exception ex){
                    try{File.WriteAllText("status.json","{\"error\":\""+ex.GetType().Name+"\",\"method\":\""+ex.TargetSite.Name+"\"}");}catch{}
                }
            }
        }
    }
}
