#pragma once
// Private feasibility implementation basis; no SQLite type crosses a public API.
#include <sqlite3.h>
#include <cstdint>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>

namespace ct::sql {
using Int = std::int64_t;
inline void check(int rc, sqlite3* db) {
    if (rc != SQLITE_OK)
        throw std::runtime_error(std::to_string(rc)+": "+(db?sqlite3_errmsg(db):sqlite3_errstr(rc)));
}
class Db {
    sqlite3* db_ = nullptr;
public:
    explicit Db(const std::string& path, bool create=false) {
        int rc=sqlite3_open_v2(path.c_str(), &db_,
            SQLITE_OPEN_READWRITE | (create?SQLITE_OPEN_CREATE:0) | SQLITE_OPEN_NOMUTEX, nullptr);
        if(rc!=SQLITE_OK) {
            std::string msg=db_?sqlite3_errmsg(db_):sqlite3_errstr(rc);
            if(db_)sqlite3_close(db_);
            throw std::runtime_error(msg);
        }
        try {
            check(sqlite3_extended_result_codes(db_,1),db_);
            check(sqlite3_busy_timeout(db_,5000),db_);
            exec("PRAGMA foreign_keys=ON; PRAGMA synchronous=FULL; "
                 "PRAGMA cache_size=-8192; PRAGMA temp_store=FILE;");
        } catch (...) {sqlite3_close(db_);throw;}
    }
    ~Db(){sqlite3_close(db_);}
    Db(const Db&)=delete; Db& operator=(const Db&)=delete;
    sqlite3* get() const {return db_;}
    void exec(const char* sql) {
        char* err=nullptr;const int rc=sqlite3_exec(db_,sql,nullptr,nullptr,&err);
        if(rc!=SQLITE_OK) {std::string msg=err?err:sqlite3_errmsg(db_);sqlite3_free(err);
            throw std::runtime_error(std::to_string(rc)+": "+msg);}
    }
    Int last_id() const {return sqlite3_last_insert_rowid(db_);}
    int changes() const {return sqlite3_changes(db_);}
};
class Stmt {
    sqlite3_stmt* s_ = nullptr; Db& db_;
public:
    Stmt(Db& db,const char* sql):db_(db) {check(sqlite3_prepare_v2(db.get(),sql,-1,&s_,nullptr),db.get());}
    ~Stmt(){sqlite3_finalize(s_);}
    Stmt(const Stmt&)=delete; Stmt& operator=(const Stmt&)=delete;
    void bind(int i,Int x){check(sqlite3_bind_int64(s_,i,x),db_.get());}
    void bind(int i,std::string_view x){check(sqlite3_bind_text64(s_,i,x.data(),x.size(),SQLITE_TRANSIENT,SQLITE_UTF8),db_.get());}
    void null(int i){check(sqlite3_bind_null(s_,i),db_.get());}
    bool row(){int rc=sqlite3_step(s_);if(rc==SQLITE_ROW)return true;if(rc==SQLITE_DONE)return false;check(rc,db_.get());return false;}
    void done(){if(row())throw std::runtime_error("unexpected row");reset();}
    void reset(){check(sqlite3_reset(s_),db_.get());check(sqlite3_clear_bindings(s_),db_.get());}
    Int integer(int i)const{return sqlite3_column_int64(s_,i);}
    bool is_null(int i)const{return sqlite3_column_type(s_,i)==SQLITE_NULL;}
    std::string str(int i)const{auto p=sqlite3_column_text(s_,i);return p?std::string(reinterpret_cast<const char*>(p),sqlite3_column_bytes(s_,i)):std::string();}
};
class Tx {
    Db& db_;bool active_=true;
public:
    explicit Tx(Db& d,bool write=true):db_(d){db_.exec(write?"BEGIN IMMEDIATE":"BEGIN");}
    ~Tx(){if(active_)try{db_.exec("ROLLBACK");}catch(...){}}
    Tx(const Tx&)=delete;Tx& operator=(const Tx&)=delete;
    void commit(){db_.exec("COMMIT");active_=false;}
};
inline Int scalar(Db& db,const char* sql){Stmt s(db,sql);if(!s.row())throw std::runtime_error("no scalar");auto value=s.integer(0);if(s.row())throw std::runtime_error("multiple rows");return value;}
}
