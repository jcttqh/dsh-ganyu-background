using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Windows.Automation;
using System.Collections.Generic;

namespace GanyuChat {
    // Only element types, runtime identifiers and layout classes are needed
    // for tracking. Request accessible text solely for a new answer bubble.
    internal sealed class DotNode {
        internal string Kind, Classes, Id, Text;
        internal readonly List<DotNode> Children=new List<DotNode>();
        internal Func<DotNode> Details;
        internal bool Has(string cls){
            return Classes!=null && (" "+Classes+" ").IndexOf(" "+cls+" ",StringComparison.Ordinal)>=0;
        }
        internal DotNode First(string cls){
            if(Has(cls))return this;
            foreach(var node in Children){
                var found=node.First(cls);
                if(found!=null)return found;
            }
            return null;
        }
        internal static void Collect(DotNode node,string cls,List<DotNode> result){
            if(node.Has(cls)){result.Add(node);return;}
            foreach(var child in node.Children)Collect(child,cls,result);
        }
    }

    internal static class DotAccessibility {
        static readonly int session=Process.GetCurrentProcess().SessionId;
        static AutomationElement Window(){
            IntPtr found=IntPtr.Zero;
            foreach(var process in Process.GetProcessesByName("ChatGPT")){
                using(process){
                    var hwnd=process.MainWindowHandle;
                    if(hwnd==IntPtr.Zero || process.SessionId!=session)continue;
                    string path=process.MainModule.FileName;
                    if(!path.StartsWith(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),
                        @"WindowsApps\OpenAI.Codex_"),StringComparison.OrdinalIgnoreCase) ||
                        !path.EndsWith(@"\app\ChatGPT.exe",StringComparison.OrdinalIgnoreCase))continue;
                    if(found!=IntPtr.Zero)return null;
                    found=hwnd;
                }
            }
            return found==IntPtr.Zero?null:AutomationElement.FromHandle(found);
        }

        static DotNode Read(AutomationElement scope,bool details){
            var req=new CacheRequest();
            req.TreeScope=TreeScope.Subtree;
            req.TreeFilter=Automation.RawViewCondition;
            req.Add(AutomationElement.ControlTypeProperty);
            req.Add(AutomationElement.ClassNameProperty);
            req.Add(AutomationElement.IsPasswordProperty);
            req.Add(AutomationElement.RuntimeIdProperty);
            if(details)req.Add(AutomationElement.NameProperty);
            int budget=30000;
            return ConvertNode(scope.GetUpdatedCache(req),0,details,ref budget);
        }

        static DotNode ConvertNode(AutomationElement e,int depth,bool details,ref int budget){
            if(depth>96 || --budget<0)throw new InvalidDataException();
            var a=e.Cached;
            string kind=a.ControlType.ProgrammaticName.Substring("ControlType.".Length);
            var n=new DotNode{Kind=kind,Classes=a.ClassName??""};
            if(a.IsPassword || kind=="Edit" || kind=="Menu" || kind=="MenuItem")return n;
            if(n.Has("message-row")){
                int[] rid=e.GetCachedPropertyValue(AutomationElement.RuntimeIdProperty) as int[];
                if(rid==null || rid.Length==0)rid=e.GetRuntimeId();
                n.Id=String.Join(".",rid);
            }
            if(!details && n.Has("message-bubble")){
                n.Details=delegate{return Read(e,true);};
                return n;
            }
            if(details && kind=="Text")n.Text=a.Name;
            if(kind=="Button" || kind=="Image" || kind=="Hyperlink" || n.Has("sr-only"))return n;
            var children=e.CachedChildren;
            if(children!=null)foreach(AutomationElement child in children)
                n.Children.Add(ConvertNode(child,depth+1,details,ref budget));
            return n;
        }

        internal static DotFrame Snapshot(){
            var root=Window();
            return root==null?null:Extract(Read(root,false));
        }

        internal static DotFrame Extract(DotNode tree){
            var panels=new List<DotNode>();
            DotNode.Collect(tree,"conversation-viewport",panels);
            if(panels.Count!=1)return null;
            var lists=new List<DotNode>();
            DotNode.Collect(panels[0],"message-list",lists);
            if(lists.Count!=1)return null;
            var list=lists[0];
            var indicator=list.First("typing-indicator");
            if(indicator==null)return null;
            var frame=new DotFrame{Typing=indicator.Children.Count!=0};
            var rows=new List<DotNode>();
            int self=-1;
            foreach(var row in list.Children){
                if(!row.Has("message-row"))continue;
                if(String.IsNullOrEmpty(row.Id))return null;
                frame.Rows.Add(row.Id);
                rows.Add(row);
                if(row.Has("self")){frame.User=row.Id;self=rows.Count-1;}
            }
            // An empty conversation (or a greeting without a self row) is
            // still a valid structural baseline. Never expose its text.
            if(self<0)return frame;
            var last=rows[rows.Count-1];
            frame.Self=self==rows.Count-1;
            if(frame.Self || frame.Typing || last.Has("grouped-next"))return frame;
            // Grouped rows can share the action bar on the last bubble.
            var end=last.First("message-body");
            if(end==null || end.First("message-inline-actions")==null)return frame;
            frame.ReadAnswer=delegate(int index){
                if(index<=self || index>=rows.Count)return null;
                var row=rows[index];
                var bodies=new List<DotNode>();
                DotNode.Collect(row,"message-body",bodies);
                var line=new StringBuilder();
                bool found=false;
                foreach(var body in bodies){
                    var bubbles=new List<DotNode>();
                    DotNode.Collect(body,"message-bubble",bubbles);
                    foreach(var bubble in bubbles){
                        var current=bubble.Details==null?bubble:bubble.Details();
                        if(current==null || !current.Has("message-bubble"))return null;
                        if(line.Length>0 && line[line.Length-1]!='\n')line.Append('\n');
                        Append(current,line,false);
                        found=true;
                    }
                }
                if(!found)return null;
                return line.ToString().Trim();
            };
            return frame;
        }

        static void Append(DotNode n,StringBuilder b,bool content){
            if(b.Length>=32768 || n.Kind=="Edit" || n.Kind=="Button" || n.Kind=="Image" ||
               n.Kind=="Hyperlink" || n.Kind=="Table" || n.Kind=="DataGrid" || n.Kind=="DataItem" ||
               n.Has("sr-only") || n.Has("message-inline-actions") || n.Has("self") ||
               (n.Classes??"").IndexOf("code",StringComparison.OrdinalIgnoreCase)>=0)return;
            bool block=n.Has("markdown-prose-text") || n.Kind=="ListItem";
            if(n.Kind=="Text" && content && !String.IsNullOrWhiteSpace(n.Text)){
                b.Append(n.Text,0,Math.Min(n.Text.Length,32768-b.Length));
                return;
            }
            foreach(var child in n.Children)Append(child,b,content || block);
            if(block && b.Length>0 && b.Length<32768)b.Append('\n');
        }
    }
}
