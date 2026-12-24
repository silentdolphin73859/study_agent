"""Local browser only. Short-lived exports are isolated by subject and random job token."""
from contextlib import closing
import json
import logging
from pathlib import Path
import secrets
import sqlite3
import tempfile
import threading

from . import mobile_content as content, mobile_export, study_console, subjects

_jobs = {}
_slots = threading.BoundedSemaphore(2)


def _generate(token, job, target, rows, settings):
    def save(n, data):
        (Path(job["temp"].name)/str(n)).write_bytes(data)

    def progress(n, title):
        if job.get("cancel"):
            raise InterruptedError
        job["status"] = dict(state="running", done=n-1, total=len(rows), title=title)

    try:
        result = mobile_export.build(rows,target,settings,save,progress)
        job["status"] = dict(state="ready",**result)
    except InterruptedError:
        job["status"] = dict(state="error", message="已取消导出")
    except ValueError as exc:
        job["status"] = dict(state="error", message=str(exc))
    except Exception:
        logging.exception("UniSchedule export failed")
        job["status"] = dict(state="error", message="生成文件失败，请检查资料与本地空间。")
    finally:
        _slots.release()
        def expire():
            _jobs.pop(token,None)
            job["temp"].cleanup()
        if job.get("cancel"):
            expire()
        else:
            timer = threading.Timer(1800,expire)
            timer.daemon=True
            timer.start()


def handle(handler, path, data, lock, connect, get_target):
    if getattr(handler,"public_demo",False) or not study_console.browser_request(handler,post=True):
        return handler._json({"error":"请从本机看板导出。"},403)
    if not isinstance(data,dict):
        return handler._json({"error":"无效请求"},400)
    action = path.removeprefix("/api/mobile-export/")
    try:
        with lock:
            if subjects.current()!=data.get("subject"):
                return handler._json({"error":"学科已切换，请重新选择。"},409)
            target = get_target("")
            if action in ("status","download","cancel"):
                job = _jobs.get(str(data.get("token")))
                if not job or job["subject"]!=target["slug"]:
                    raise ValueError("文件已过期，请重新生成。")
                status = job["status"]
                if action=="cancel":
                    job["cancel"]=True
                    return handler._json({"ok":True})
                if action=="status":
                    return handler._json(status)
                index = data.get("index")
                if (status["state"]!="ready" or type(index) is not int or
                        not 1<=index<=len(status["files"])):
                    raise ValueError("文件尚未生成。")
                blob=(Path(job["temp"].name)/str(index)).read_bytes()
                mime="application/zip" if status["format"]=="zip" else "application/json"
            elif action in ("catalog","prepare"):
                chats=data.get("chats",[])
                if not isinstance(chats,list):
                    raise ValueError("问答格式错误。")
                with closing(connect(readonly=True)) as conn:
                    conn.execute("BEGIN")
                    rows=content.collect(conn,target,chats)
                if action=="catalog":
                    return handler._json(dict(subject=target["slug"], rows=content.catalog(rows)))
                chosen=data.get("selected")
                if not isinstance(chosen,dict) or not chosen:
                    raise ValueError("请先选择学习内容。")
                if any(k not in rows or content.key(rows[k])!=v for k,v in chosen.items()):
                    raise ValueError("所选资料已变更，请重新打开导出窗口。")
                if not isinstance(data.get("course"),str) or data.get("format") not in ("zip","json"):
                    raise ValueError("请检查课程名称和格式。")
                token=secrets.token_urlsafe(24)
                job=dict(temp=tempfile.TemporaryDirectory(prefix="study-mobile-"),
                         status=dict(state="running",done=0,total=len(chosen)),subject=target["slug"])
                if not _slots.acquire(False):
                    job["temp"].cleanup()
                    raise ValueError("有两项导出正在进行，请稍后再试。")
                _jobs[token]=job
                threading.Thread(target=_generate,daemon=True,
                    args=(token,job,target,[v for k,v in rows.items() if k in chosen],data)).start()
                return handler._json({"token":token})
            else:
                return handler._json({"error":"未知操作"},404)
        return handler._send(200,blob,mime)
    except (OSError,sqlite3.Error,json.JSONDecodeError):
        logging.exception("Could not load mobile export")
        return handler._json({"error":"读取导出资料失败，请检查当前学科的文件。"},400)
    except ValueError as exc:
        return handler._json({"error":str(exc)},400)
