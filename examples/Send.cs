using System;
using System.IO;
using System.Net;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;
using System.Text;

[DataContract]
public class Result {
    [DataMember] public string id;
    [DataMember] public string status;
}
class Send {
    static Result Call(string path, string data=null) {
        var key = Environment.GetEnvironmentVariable("JAMPA_KEY");
        var token = Environment.GetEnvironmentVariable("JAMPA_REQUEST");
        if (String.IsNullOrEmpty(key) || String.IsNullOrEmpty(token))
            throw new Exception("Set JAMPA_KEY and JAMPA_REQUEST");
        var req = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:5086/v1/" + path);
        req.Proxy=null;
        req.AllowAutoRedirect=false;
        req.Timeout=10000;
        req.Headers["Authorization"]="Bearer "+key;
        req.Headers["Idempotency-Key"]=token+"."+path.Split('/')[0];
        if (data!=null) {
            req.Method="POST";
            req.ContentType="application/json";
            byte[] bytes=Encoding.UTF8.GetBytes(data);
            req.ContentLength=bytes.Length;
            using (var stream=req.GetRequestStream()) stream.Write(bytes,0,bytes.Length);
        }
        using (var res=req.GetResponse())
        using (var stream=res.GetResponseStream())
            return (Result)new DataContractJsonSerializer(typeof(Result)).ReadObject(stream);
    }
    static void Main() {
        Result q=Call("quotes", @"{""to"":""+231000000001"",""sender"":""JAMPA"",""purpose"":""service"",""template"":""notice"",""text"":""Your order is ready."",""reference"":""order-1""}");
        Result m=Call("messages", @"{""quote_id"":""" + Guid.Parse(q.id) + @"""}");
        var result=Call("messages/"+Guid.Parse(m.id));
        new DataContractJsonSerializer(typeof(Result)).WriteObject(Console.OpenStandardOutput(), result);
    }
}
