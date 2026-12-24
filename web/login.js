"use strict";
document.getElementById("login").addEventListener("submit", async event => {
    event.preventDefault();
    const button = event.target.querySelector("button");
    const error = document.getElementById("login-error");
    button.disabled = true; error.textContent = "";
    try {
        const response = await fetch("/api/login", {method:"POST", headers:{"Content-Type":"application/json"},
            body:JSON.stringify({username:document.getElementById("username").value,password:document.getElementById("password").value})});
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || "Sign in failed");
        location.replace("/");
    } catch (e) {error.textContent = e.message; button.disabled = false;}
});
