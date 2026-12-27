using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

namespace GanyuChat {
    // Only the route of the signed-in desktop and its single matching thread
    // are queried. Never choose a thread by file size, recency, or title.
    internal sealed class CodexRoute {
        readonly string settings, index, sessions;
        readonly JavaScriptSerializer json=new JavaScriptSerializer{MaxJsonLength=16384,RecursionLimit=8};
        static readonly Regex local=new Regex(
            @"^/local/(?:(client-new-thread)(?::|%3a))?([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})/?(?:[?#].*)?$",
            RegexOptions.IgnoreCase|RegexOptions.CultureInvariant);

        internal CodexRoute(string home=null) {
            home=home??Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),".codex");
            settings=Path.Combine(home,".codex-global-state.sqlite");
            index=Path.Combine(home,"state_5.sqlite");
            sessions=Path.GetFullPath(Path.Combine(home,"sessions"))+Path.DirectorySeparatorChar;
        }
        internal string SelectedFile(){
            string id;
            using(var db=new Reader(settings)){
                var account=db.One("SELECT value FROM settings WHERE scope='global' AND key='electron-renderer-content-owner'");
                if(String.IsNullOrEmpty(account))return null;
                string owner=json.Deserialize<string>(account);
                if(String.IsNullOrWhiteSpace(owner))return null;
                var raw=db.One("SELECT value FROM settings WHERE scope=? AND key='desktop-last-route-v1'",
                               "electron-owner-atoms:"+owner);
                if(String.IsNullOrEmpty(raw))return null;
                object field;
                var row=json.Deserialize<Dictionary<string,object>>(raw);
                if(row==null||!row.TryGetValue("route",out field))return null;
                var match=local.Match(field as string??"");
                if(!match.Success)return null;
                id=match.Groups[2].Value.ToLowerInvariant();
                if(match.Groups[1].Success){
                    // A provisional local route may precede creation of the thread.
                    // Resolve only its exact binding in this desktop account.
                    var map=db.One("SELECT value FROM settings WHERE scope=? AND key='client-thread-bindings-v1'",
                                   "electron-owner-atoms:"+owner);
                    if(String.IsNullOrEmpty(map))return null;
                    var reader=new JavaScriptSerializer{MaxJsonLength=2097152,RecursionLimit=5};
                    var bindings=reader.Deserialize<Dictionary<string,object>>(map);
                    Guid real;
                    if(bindings==null || !bindings.TryGetValue("client-new-thread:"+id,out field) ||
                       !Guid.TryParseExact(field as string,"D",out real))return null;
                    id=real.ToString("D");
                }
            }
            string file;
            using(var db=new Reader(index)){
                file=db.One("SELECT rollout_path FROM threads WHERE id=? AND archived=0 AND source='vscode' "+
                            "AND thread_source='user' AND agent_path IS NULL AND agent_role IS NULL "+
                            "AND attached_thread_parent_id IS NULL",id);
            }
            if(String.IsNullOrEmpty(file))return null;
            if(file.StartsWith(@"\\?\",StringComparison.Ordinal))file=file.Substring(4);
            if(!file.StartsWith(sessions,StringComparison.OrdinalIgnoreCase))return null;
            file=Path.GetFullPath(file);
            if(!file.StartsWith(sessions,StringComparison.OrdinalIgnoreCase)||
                !Path.GetFileName(file).StartsWith("rollout-",StringComparison.OrdinalIgnoreCase)||
                !file.EndsWith("-"+id+".jsonl",StringComparison.OrdinalIgnoreCase))return null;
            return file;
        }

        // Open read-only for each short poll and release all statements promptly.
        // UTF-16 paths from SQLite are copied before the statement is finalized.
        sealed class Reader : IDisposable {
            const string Lib="winsqlite3.dll";
            [DllImport(Lib,CallingConvention=CallingConvention.Cdecl)] static extern int sqlite3_open_v2(byte[] p,out IntPtr db,int flags,IntPtr vfs);
            [DllImport(Lib,CallingConvention=CallingConvention.Cdecl)] static extern int sqlite3_close(IntPtr db);
            [DllImport(Lib,CallingConvention=CallingConvention.Cdecl)] static extern int sqlite3_busy_timeout(IntPtr db,int ms);
            [DllImport(Lib,CallingConvention=CallingConvention.Cdecl,CharSet=CharSet.Unicode,ExactSpelling=true)]
            static extern int sqlite3_prepare16_v2(IntPtr db,string sql,int length,out IntPtr stmt,IntPtr tail);
            [DllImport(Lib,CallingConvention=CallingConvention.Cdecl,CharSet=CharSet.Unicode,ExactSpelling=true)]
            static extern int sqlite3_bind_text16(IntPtr stmt,int n,string text,int length,IntPtr copy);
            [DllImport(Lib,CallingConvention=CallingConvention.Cdecl)] static extern int sqlite3_step(IntPtr stmt);
            [DllImport(Lib,CallingConvention=CallingConvention.Cdecl)] static extern IntPtr sqlite3_column_text16(IntPtr stmt,int col);
            [DllImport(Lib,CallingConvention=CallingConvention.Cdecl)] static extern int sqlite3_finalize(IntPtr stmt);
            IntPtr handle;
            public Reader(string path){
                if(sqlite3_open_v2(Encoding.UTF8.GetBytes(path+"\0"),out handle,1,IntPtr.Zero)!=0){
                    Dispose();throw new IOException("Codex index unavailable");
                }
                sqlite3_busy_timeout(handle,65);
            }
            public string One(string sql,string value=null){
                IntPtr st=IntPtr.Zero;
                try{
                    if(sqlite3_prepare16_v2(handle,sql,-1,out st,IntPtr.Zero)!=0)throw new IOException("Codex metadata unavailable");
                    if(value!=null && sqlite3_bind_text16(st,1,value,-1,new IntPtr(-1))!=0)throw new IOException("Invalid parameter");
                    int status=sqlite3_step(st);
                    if(status==101)return null;
                    if(status!=100)throw new IOException("Codex index busy");
                    return Marshal.PtrToStringUni(sqlite3_column_text16(st,0));
                }finally{if(st!=IntPtr.Zero)sqlite3_finalize(st);}
            }
            public void Dispose(){if(handle!=IntPtr.Zero){sqlite3_close(handle);handle=IntPtr.Zero;}}
        }
    }
}
