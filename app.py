.
    with connect() as c:
        for key in allowed:
            val = request.form.get(key)
            if val is not None: c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",(key,val[:250]))
    flash("Enfòmasyon biznis la mete ajou.", "success")
    return redirect(url_for("admin"))

@app.get("/health")
def health(): return {"status":"ok"}

@app.get("/manifest.json")
def manifest():
    return {"name":"JAMES BUSINESS","short_name":"JAMES BIZ","start_url":"/","display":"standalone","background_color":"#f4f7fb","theme_color":"#071b36","icons":[]}

if __name__ == "__main__":
    app.run(debug=False)
