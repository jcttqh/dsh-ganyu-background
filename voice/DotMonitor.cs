using System;
using System.Collections.Generic;
using System.Text;

namespace GanyuChat {
    internal sealed class DotFrame {
        internal readonly List<string> Rows=new List<string>();
        internal string User;
        internal bool Self, Typing;
        internal Func<int,string> ReadAnswer;
        internal string Tail {get {return Rows[Rows.Count-1];}}
    }

    // Keep one cursor per selected room, in memory. Opening a completed chat
    // only sets the baseline. Each subsequent self row starts a new turn.
    internal sealed class DotMonitor {
        string user, tail, candidate, candidateRow, turn, cursor, lastText;
        long since, began, probeUntil;
        bool typing;
        readonly HashSet<string> seen=new HashSet<string>();
        internal bool Generating {get{return turn!=null && (cursor==null || typing || candidate!=null);}}

        void ClearCandidate(){candidate=null;candidateRow=null;since=0;}
        MessageEvent Event(string type,string text=null){
            return new MessageEvent{type=type,source="dot",turn=turn,text=text};
        }
        MessageEvent Close(){
            var ev=turn!=null && cursor==null?Event("Interrupt"):null;
            turn=cursor=lastText=null;
            typing=false;probeUntil=0;
            ClearCandidate();
            return ev;
        }
        internal MessageEvent Update(DotFrame f,long now){
            if(f==null || f.User==null || f.Rows.Count==0){ClearCandidate();return null;}
            bool changed=user!=f.User;
            int previous=tail==null?-1:f.Rows.IndexOf(tail);
            int prompt=f.Rows.IndexOf(f.User);
            bool appended=previous>=0 && previous<prompt;
            bool live=f.Self && f.Typing;
            user=f.User;
            tail=f.Tail;
            if(changed){
                var interrupted=Close();
                if(!seen.Add(user) || (!appended && !live))return interrupted;
                turn=Guid.NewGuid().ToString("N");
                began=now;
                return Event("UserPromptSubmit");
            }
            if(turn==null)return null;
            if(now-began>=1200000)return Close();
            typing=f.Typing;
            if(typing)probeUntil=now+5000;
            if(typing || f.Self || f.ReadAnswer==null){
                ClearCandidate();return null;
            }
            int anchor=cursor==null?prompt:f.Rows.IndexOf(cursor);
            // A missing anchor may mean scrolling or a partial accessibility tree.
            if(prompt<0 || anchor<prompt){ClearCandidate();return null;}
            // After the short same-row editing window, watch only row IDs.
            // Later bubbles still work after an arbitrarily long pause in this turn.
            bool probe=cursor!=null && (now<=probeUntil || candidate!=null && candidateRow==cursor);
            if(!probe && cursor==tail){ClearCandidate();return null;}
            var text=new StringBuilder();
            string last=null;
            if(probe){
                last=f.ReadAnswer(anchor);
                if(last==null){ClearCandidate();return null;}
                if(last.Length>lastText.Length && last.StartsWith(lastText,StringComparison.Ordinal)){
                    string more=Reply.Expansion(lastText,last);
                    if(more!=null)text.Append(more);
                }
                if(cursor==tail && text.Length==0){ClearCandidate();return null;}
            }
            for(int i=anchor+1;i<f.Rows.Count;i++){
                last=f.ReadAnswer(i);
                if(last==null){ClearCandidate();return null;}
                if(text.Length>0 && text.Length<32768)text.Append('\n');
                text.Append(last,0,Math.Min(last.Length,32768-text.Length));
            }
            string answer=text.ToString().Trim();
            if(candidateRow!=tail || candidate!=answer){
                candidateRow=tail;candidate=answer;since=now;
                return null;
            }
            if(now-since<420)return null;
            var message=Event(cursor==null?"Stop":"Continue",answer);
            cursor=tail;lastText=last;probeUntil=now+5000;
            ClearCandidate();
            return message;
        }
    }
}
