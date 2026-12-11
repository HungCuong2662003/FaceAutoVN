import uiautomator2 as u2
d = u2.connect("127.0.0.1:5555")

print("OK exists:", d(text="OK").exists)
if d(text="OK").exists:
    print("OK bounds:", d(text="OK").info["bounds"])

print("Not now exists:", d(text="Not now").exists)
if d(text="Not now").exists:
    print("Not now bounds:", d(text="Not now").info["bounds"])

print("Save exists:", d(textContains="Save").exists)

# Let's inspect all elements with text or description
for el in d(clickable=True):
    print("Clickable:", el.info.get("className"), el.info.get("text"), el.info.get("contentDescription"), el.info.get("bounds"))
