@echo off
rem 在默认浏览器打开一个全新的 Easel 对话（不受「续接上次会话」影响）。
rem 等价于网页地址后面加 ?new=1；前端会建新会话、清掉参数，刷新不会重复新建。
start "" "http://localhost:7860/?new=1"
