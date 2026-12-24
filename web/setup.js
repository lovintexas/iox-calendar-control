"use strict";
document.getElementById("setup").addEventListener("submit", async event => {
    event.preventDefault();
    const button = event.target.querySelector("button"), error = document.getElementById("setup-error");
    button.disabled = true; error.textContent = "";
    try {
        const response = await fetch("/api/setup", {method:"POST", headers:{"Content-Type":"application/json"},
            body:JSON.stringify({code:document.getElementById("code").value.trim(),
                password:document.getElementById("password").value,confirm:document.getElementById("confirm").value})});
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || "Setup failed");
        location.replace("/");
    } catch (e) {error.textContent = e.message; button.disabled = false;}
});
